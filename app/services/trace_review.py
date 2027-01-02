"""Case-bound review of postings, candidate provenance and manual selection."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import time, timedelta
from decimal import Decimal
from hashlib import file_digest
import csv
import io
import json
import threading
import unicodedata
from uuid import uuid4
import zipfile

from fastapi import HTTPException

from .. import account_keys, analysis_snapshot, bank_posting_pairs, canvas_totals, counterparty, db, event_resolution, feedback_import, funds_projection
from .. import import_originals, ledger_navigation, principal_evidence, rar_archive, source_ledger, source_transaction_status
from .. import table_amount_sign, table_contracts, table_import, time_precision, transaction_time
from ..table_mapping import ACCOUNT_CARD_FIELDS, identity_field
from . import import_layout_trial, import_report, imports, trace_group_evidence
from .cases import ServiceError


@dataclass(frozen=True)
class Review:
    case_id: int
    canvas_id: int
    anchor_id: int
    revision: str
    flow_ids: frozenset[int]
    canvas_membership: str
    directions: tuple[frozenset[int], frozenset[int]]
    trace_cards: dict = field(default_factory=dict)
    limited_principal_targets: frozenset[int] = frozenset()
    pair_receipt: dict = field(default_factory=dict, compare=False)


# A review is used under the writers' lock. It may be issued without it, by a card read beside the writers.
_reviews: dict[str, Review] = {}
_opening = threading.Lock()
_MAX_OPEN = 128
_EDGE_RELATED_LIMIT = 500
_PAIR_REVIEW_LIMIT = 64
_CARD_MIRROR_REASON = "source_card_text_pending"
_ACCOUNT_MIRROR_REASON = "source_account_text_pending"


def canvas_membership(case_id, canvas_id):
    return db.q_raw("""select sha256(coalesce(string_agg(flow_id::varchar,',' order by flow_id),''))
        as membership_digest from tracked_flows where case_id=? and canvas_id=?""",
        [case_id, canvas_id])[0]["membership_digest"]


def _issue(case_id, canvas_id, anchor_id, revision, rows, forward, reverse, *, membership, trace_cards=None,
           limited_principal_targets=()):
    token = uuid4().hex
    review = Review(case_id, canvas_id, anchor_id, revision, frozenset(rows), membership,
                    tuple(frozenset(row["id"] for row in direction) for direction in (forward, reverse)),
                    {key: tuple(item["evidence"] for item in items) for key, items in (trace_cards or {}).items()},
                    frozenset(limited_principal_targets))
    with _opening:
        while len(_reviews) >= _MAX_OPEN:
            del _reviews[next(iter(_reviews))]
        _reviews[token] = review
    return token


def _require(token, case_id, canvas_id, *, anchor_id=None):
    review = _reviews.get(token)
    if (review is None or (review.case_id, review.canvas_id) != (case_id, canvas_id)
            or anchor_id is not None and review.anchor_id != anchor_id):
        raise HTTPException(409, "核对窗口已失效，请重新打开核对")
    if analysis_snapshot.revision(case_id) != review.revision:
        raise HTTPException(409, "流水来源或关联已更新，请重新打开核对")
    if canvas_id and not db.q_raw("select 1 from canvases where case_id=? and id=?", [case_id, canvas_id]):
        raise HTTPException(409, "核对画布已失效，请重新打开核对")
    if canvas_membership(case_id, canvas_id) != review.canvas_membership:
        raise HTTPException(409, "图谱上的关系成员已更新，请重新打开核对")
    # No time limit (F30): while the case, its sources and the canvas are as
    # the review read them, the review stays usable, however long it was open.
    # Any change above rejects it, as does closing it or its eviction past
    # _MAX_OPEN open reviews.
    return review


def stands(token, case_id, canvas_id, anchor_id):
    """Whether the case and the canvas are still as this review read them."""
    try:
        _require(token, case_id, canvas_id, anchor_id=anchor_id)
    except HTTPException:
        return False
    return True


def verify_selection(token, case_id, canvas_id, removed, added):
    """The review the selection was made in; its anchor is the step the user judges."""
    review = _require(token, case_id, canvas_id)
    if removed or not set(added) <= review.flow_ids:
        raise HTTPException(409, "只能上图本次核对中手选的原始记录")
    return review


def verify_answer(token, case_id, canvas_id, anchor_id, flow_ids, kept=frozenset()):
    """The review opened at this very step listed every record the user names, but those of the answer it adds to."""
    if not set(flow_ids) - kept <= _require(token, case_id, canvas_id, anchor_id=anchor_id).flow_ids:
        raise HTTPException(409, "只能认定本次核对中列出的原始记录")


def pair_receipt(token, case_id, canvas_id, anchor_id, card):
    """Only the still-open card which triggered this exact change may claim it."""
    previous = _reviews.get(token)
    if not previous or (previous.case_id, previous.canvas_id, previous.anchor_id) != (case_id, canvas_id, anchor_id):
        return None
    receipt = previous.pair_receipt
    pair = card["review"]["pair"]
    if (not receipt or receipt["analysis_revision"] != card["analysis_revision"]
            or receipt["prior_revision"] != previous.revision
            or previous.canvas_membership != canvas_membership(case_id, canvas_id)):
        return None
    if receipt.get("kind") == "mirror_pair":
        # A two-ledger fold is not a confirmed economic event. Bridge the
        # change only to the exact pair this card proved, still folded.
        if any(group["group_key"] == receipt["group_key"] and group["verdict"] == "same"
               and group["member_ids"] == receipt["member_ids"] for group in card["mirror_groups"]):
            return receipt
    elif pair["status"] == "confirmed" and set(receipt["member_ids"]) == set(map(str, pair["candidate_ids"])):
        return receipt


def revoke(token, case_id, canvas_id):
    with _opening:
        review = _reviews.get(token)
        if review is not None and (review.case_id, review.canvas_id) == (case_id, canvas_id):
            del _reviews[token]


def clock_window(token, case_id, canvas_id, flow_ids, start, end):
    """Filter the reviewed observations, before restricting money to the anchor directions.

    Use the listing's complete active-source check. The single locator chosen for
    display need not be the only print supporting an unqualified midnight.
    """
    review = _require(token, case_id, canvas_id)
    if not set(flow_ids) <= review.flow_ids:
        raise HTTPException(409, "核对窗口外的流水不能加入时段筛选")
    try:
        clause, limits, basis = transaction_time.window(start, end)
    except (ValueError, TypeError, OverflowError):
        raise HTTPException(422, "时间格式无效，或时间边界混用了来源壁钟与显式偏移") from None
    if not clause or len(limits) == 2 and limits[0] > limits[1]:
        raise HTTPException(422, "请选择有效的交易时间区间")
    where = "case_id=? and id in (select unnest(?::bigint[]))"
    params = [case_id, flow_ids]
    if basis == "utc" and not source_ledger.any_zoned(case_id, where, params):
        raise HTTPException(422, {"code": "time_basis_incomparable", "message": "当前范围没有可与UTC窗口比较的显式时区记录"})
    try:
        selection, args, _ = source_ledger.visible_selection(case_id, where + " and " + clause, [*params, *limits])
    except HTTPException as error:
        if error.status_code != 422:
            raise
        # Insufficient precision is a normal third outcome, never an empty selection.
        return {"state": "indeterminate", "message": error.detail}
    found = {row["id"] for row in db.q_raw(f"select id from ({selection}) reviewed", args)}
    return {"state": "resolved", "flow_ids": [str(key) for key in dict.fromkeys(flow_ids) if key in found]}


def summary(token, case_id, canvas_id, flow_ids):
    review = _require(token, case_id, canvas_id)
    selected = set(flow_ids)
    if not selected <= review.flow_ids:
        raise HTTPException(409, "核对窗口外的流水不能加入连线统计")
    records = db.q("""select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""",
                   [case_id, list(selected & (review.directions[0] | review.directions[1]))])
    rows = {row["id"]: row for row in records}
    _decorate_rows(case_id, rows, {})
    return _lines(case_id, [row for row in records if row["id"] in review.directions[0]],
                  [row for row in records if row["id"] in review.directions[1]])


def _ordered(rows):
    bases = {transaction_time.basis(row) for row in rows if transaction_time.clock(row) is not None}
    if len(bases) > 1:
        return list(rows)
    return sorted(rows, key=lambda row: (transaction_time.clock(row) is None, transaction_time.clock(row)))


def _locators(case_id, flow_ids, *, include_ledger=False, unique=False, every_source=False, cited=False):
    """The registered original row of each flow, most readable source first.

    ``every_source`` keeps every registered row of the same flows in that
    order instead of only the first, for callers that fall back across them.
    """
    ledger = ("json_extract_string(r.details_json,'$.source_ledger_evidence') ledger_evidence,"
              "json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,"
              "json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,"
              "json_extract_string(r.details_json,'$.direction_basis') direction_basis,"
              "json_extract_string(r.details_json,'$.reported_status') reported_status,"
              "json_extract_string(r.details_json,'$.sign_convention') sign_convention,"
              f"json_extract_string(r.details_json,'$.{table_amount_sign.QUESTION}') sign_question,"
              f"json_extract_string(r.details_json,'$.{table_amount_sign.DIRECTION_ASKED_BY}') direction_asked_by,"
              "m.sha256 member_sha256,"
              f"json_extract_string(r.details_json,'$.{table_import.TRIAL_MEMBER_PROFILE_FIELD}') trial_member_profile,"
              if include_ledger else "")
    # A citation may only resolve an active, receipted upload. The ordinary
    # review still lists historical locations and may try another copy.
    registration = """join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
        join batches b on b.case_id=s.case_id and b.id=op.batch_id
        where s.origin='upload' and session.stage='done' and session.source_state='retained'
            and session.sha256=s.sha256 and session.size_bytes=s.size_bytes
            and json_extract_string(session.result_json,'$.source_id')=s.source_id
            and json_extract_string(session.result_json,'$.batch_id')=cast(b.id as varchar)
            """ if cited else ""
    held = []
    if cited and every_source:
        # Qualified clicks keep every existing upload and receipt gate. Only the
        # exact live D6 position can be an exception to its frozen disposition.
        from . import case_database
        flow_ids = list(flow_ids)
        try:
            checked = case_database.reopened_links(case_id, flow_ids)
        except case_database.SnapshotError:
            return []  # A damaged support cannot stand for an earlier qualified click.
        if checked:
            held = list(zip(*checked))
    if cited:
        extra = """or (r.flow_id,r.source_id,r.record_no,r.member_path,r.source_row) in (
            select unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::bigint[]))""" if held else ""
        registration += f"and (r.disposition in ('imported','duplicate') {extra})"
    unique_filter = "count(*) over (partition by r.flow_id)=1 and " if unique else ""
    preference = "(session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no"
    # During a multi-batch withdrawal the planner may hash the entire
    # journal including original-row JSON before applying the ID filter.
    # Materialize only the narrow, requested links first. Keep every source
    # of each requested flow until the original preference/uniqueness test.
    return db.q_raw(f"""with selected as materialized (
            select case_id,flow_id,source_id,source_row from flow_sources
            where case_id=? and flow_id in (select unnest(?::bigint[]))
        ), originals as materialized (
            select fs.flow_id, r.case_id, r.source_id, r.record_no, r.source_row, r.member_path,
                   {"r.record_key," if cited else ""}r.disposition, r.reason_code, r.details_json
              from import_records r join selected fs
                on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
             where r.case_id=? and r.disposition<>'removed'
        )
        select r.flow_id,s.source_id,s.sha256,s.filename,s.parser_version,r.member_path,r.source_row,
              {"r.record_key,op.batch_id,session.revoked_revision," if cited else ""}
              r.disposition,{"r.reason_code," if unique else ""}{ledger}
              r.record_no,json_extract_string(r.details_json,'$.sheet') sheet,m.encoding,session.suffix,
              json_extract_string(r.details_json,'$.resolution_evidence') identity_evidence,
              json_extract_string(r.details_json,'$.source_field_evidence') field_evidence,
              json_extract_string(r.details_json,'$.source_account_column') account_column,
              json_extract_string(r.details_json,'$.bank_posting_pair_evidence') is not null native_pair_contract,
              json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.header_scope') header_scope,
              json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.source_direction') direction
        from originals r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
        {registration}
        {"" if every_source else f"qualify {unique_filter}row_number() over (partition by r.flow_id order by {preference})=1"}
        order by r.flow_id{f",{preference}" if every_source else ""}""", [case_id, list(flow_ids), case_id, *held])


def _review_table_summary(receipt):
    summary = json.loads(receipt["result_json"] or "{}").get("table_summary") or {}
    request = json.loads(receipt["request_json"] or "{}")
    if request.get("_table_overrides") and not request.get("_manual_mapping_evidence_v1"):
        # Old overrides could replace all competing candidates before their
        # selected column was recorded as an exact hint. Keep the location
        # as a competing mapping, without giving it source-role authority.
        summary["mapping_evidence"] = [
            {**entry, "basis": "manual_override", "choice_unknown": True}
            if entry.get("field") in ACCOUNT_CARD_FIELDS and entry.get("basis") == "exact_header_alias" else entry
            for entry in (summary.get("mapping_evidence") or [])
        ]
    return summary


def _recorded_counter_columns(case_id, locators):
    source_ids = {entry["source_id"] for entry in locators.values()
                  if not entry["identity_evidence"] and not entry["native_pair_contract"]}
    if not source_ids:
        return
    evidence, headers = {}, defaultdict(set)
    card_regions = set()
    for receipt in db.q_raw("""select import_id,result_json,request_json from import_sessions
            where case_id=? and import_id in (select unnest(?::varchar[]))""", [case_id, list(source_ids)]):
        summary = _review_table_summary(receipt)
        for field in summary.get("mapping_evidence") or []:
            key = (receipt["import_id"], field.get("member_path"), str(field.get("header_row")))
            basis, label = field.get("basis"), field.get("column")
            headers[key[:2]].add(key[2])
            if field.get("field") == "counter_card":
                card_regions.add(key)
            elif (field.get("field") == "counter_account" and str(field.get("candidate_count")) == "1"
                  and (basis == "exact_header_alias" or basis == "explicit_identity_role"
                       and label in {"交易对方账卡号", "交易对手账卡号"})):
                evidence[key] = label
    for entry in locators.values():
        scope = entry["header_scope"]
        if not scope and entry["disposition"] == "imported" and len(only := headers[entry["source_id"], entry["member_path"]]) == 1:
            [scope] = only  # The record names no heading, and its table has one alone.
        key = (entry["source_id"], entry["member_path"], scope)
        # An empty account cell may have been replaced by a card in the
        # financial endpoint. Column metadata cannot establish this row's type.
        if key not in card_regions:
            entry["counter_column"] = evidence.get(key)


def _review_book_direction(row, identity, locator, marker, excerpts):
    own = row.get("self_account")
    direction = trace_group_evidence._direction(row, own) if own else None
    if direction is None:
        return None, None
    own_side = "payer" if direction == "out" else "payee"
    ledger = json.loads(locator.get("ledger_evidence") or "{}")
    if identity.get("role") == "transaction":
        if identity.get("own_side") not in (None, "", own_side):
            return None, None
        proved = {role + "_account": endpoint.get("account") or endpoint.get("card")
                  for role, endpoint in identity["endpoints"].items()}
    elif not identity and ledger.get("kind") == "financial" and ledger["direction"] == direction:
        proved = ledger["row"]
    else:
        return None, None
    source = {field: bank_posting_pairs._identifier(row.get("raw_" + field))
              for field in ("self_account", "payer_account", "payee_account")}
    if (trace_group_evidence._direction(source, source["self_account"]) != direction
            or any(value != proved.get(field) for field, value in source.items())):
        return None, None
    markers = {cell["raw"] for cell in excerpts if cell.get("field") == "direction" and cell.get("raw")}
    if marker:
        markers.add(marker)
    if not markers:
        return direction, "source_own_endpoint"
    for original in markers:
        label = table_import._enum(original)
        meaning = "in" if label in table_import._IN else "out" if label in table_import._OUT else None
        if meaning is None and original == ledger.get("source_direction"):
            meaning = ledger.get("direction")
        if meaning != direction:
            return None, None
    return direction, "source_marker"


# What says a direction where the balances of the ledger gave it.
_TOLD_BY_BALANCES = frozenset((table_amount_sign.BOOK_BASIS, table_amount_sign.RUNNING_BASIS, table_amount_sign.WITNESS_BASIS,
                               table_amount_sign.CODE_BASIS, table_amount_sign.PEER_BASIS, table_contracts.CHAIN_DIRECTION_BASIS))


def _booked_direction(row, locator):
    """The direction of a posting whose import keeps no snapshot of the original: the user said what its word means
    ("user_word"), the balances of its ledger did ("balances"), its table writes one way of payment with a minus
    ("amount_sign"), or the original writes it in a way the import read ("source_words"). It proves nothing; it only says
    what was booked, and by whom."""
    basis = locator.get("direction_basis")
    if locator.get("ledger_evidence") or locator.get("identity_evidence") or locator.get("disposition") != "imported" or not basis:
        return None, None
    direction = trace_group_evidence._direction(row, row["self_account"]) if row.get("self_account") else None
    written = {field: row.get("raw_" + field) for field in ("self_account", "payer_account", "payee_account")}
    if direction is None or trace_group_evidence._direction(written, written["self_account"]) != direction:
        return None, None
    if (locator.get("sign_convention") == table_amount_sign.STATED_CONVENTION
            or basis in (table_amount_sign.ANSWER_BASIS, table_amount_sign.FOLLOWED_BASIS)):
        return direction, "user_word"
    if basis in _TOLD_BY_BALANCES or basis == table_amount_sign.SIGN_BASIS:
        # A row counted while its direction is still asked is not settled by them.
        return (None, None) if _asks_direction(locator) else (
            direction, "amount_sign" if basis == table_amount_sign.SIGN_BASIS else "balances")
    return (direction, "source_words") if basis == "explicit_direction" else (None, None)


def _asks_direction(locator):
    """Whether a row counts while the way it moved is asked, at itself or at another row of its table."""
    return (json.loads(locator.get("sign_question") or "{}").get("field") == "direction"
            or bool(locator.get("direction_asked_by")))


def _review_time_precision(row, locator):
    return time_precision.of(row.get("trade_time"), locator)


def _recorded_card_posting(row, locator):
    if (locator is None or locator["parser_version"] != table_import.BANK_FEEDBACK39_TRIAL_PROFILE
            or locator["disposition"] != "imported" or not locator["header_scope"]
            or _review_time_precision(row, locator)[0] != "time"):
        return None
    ledger = json.loads(locator["ledger_evidence"] or "{}")
    card = ledger.get("own_card")
    if (ledger.get("kind") != "financial" or card != row.get("source_own_card")
            or not isinstance(card, str) or not 12 <= len(card) <= 24
            or not card.isascii() or not card.isdecimal() or len(set(card)) < 2):
        return None
    direction, _ = _review_book_direction(row, {}, locator, locator.get("direction"), [])
    if direction is None:
        return None
    other = row.get("raw_payee_account" if direction == "out" else "raw_payer_account")
    return direction, card, other


def pair_review(case_id, anchor, *, product=False, limit=_PAIR_REVIEW_LIMIT, source_cache=None):
    result = _pair_review(case_id, anchor, product=product, limit=limit, source_cache=source_cache)
    # A pair the two-ledger rules folded is that rule's conclusion here too (ruling of 2026-12-04 on S2b),
    # unless a competing record contests it (mirror_pairs.rule_conclusions).
    from .. import mirror_pairs
    if rule := mirror_pairs.rule_conclusions(case_id, [anchor["id"]]).get(int(anchor["id"])):
        result = {**result, "two_ledger_rule": rule}
    if (product and result["status"] == "unknown" and result["reason"] == "no_scoped_event_proof"
            and not result["candidate_ids"] and not result["more"]):
        from . import trial_pair_comparison

        if window := trial_pair_comparison.archive_nearby_observations(case_id, anchor, limit):
            return {**result, "source_observation_window": window}
    return result


def _pair_review(case_id, anchor, *, product, limit, source_cache):
    """Add source-scoped leads to the existing economic review."""
    from . import book_scope, trial_pair_comparison

    official = event_resolution.review_pair(case_id, anchor, limit=limit)
    if product and official["status"] == "unknown" and official["reason"] in {
            "voucher_candidate_only", "no_scoped_event_proof"}:
        anchor_id = int(anchor["id"])
        journals = {} if source_cache is None else source_cache
        pairs = trial_pair_comparison.canvas_ledger_pairs(case_id, {anchor_id}, include_competition=True,
                                                           source_cache=journals)
        if len(pairs) == 1 and not event_resolution.members(case_id, pairs[0]["flow_ids"]):
            [proof] = pairs
            [peer] = set(proof["flow_ids"]) - {anchor_id}
            peer = str(peer)
            if limit < _PAIR_REVIEW_LIMIT:
                official = event_resolution.review_pair(case_id, anchor, limit=_PAIR_REVIEW_LIMIT)
            competition = proof.get("competition", {}).get(anchor_id)
            ids = list(dict.fromkeys([peer, *(competition["candidate_ids"] if competition else ()), *official["candidate_ids"]]))
            shown = ids[:limit]
            vouchers = set(official.get("voucher_candidate_ids", ()))
            total = max(len(ids), competition["candidate_total"]) if competition else len(ids)
            exact = not official["more"] and (not competition or competition["all_candidates_linked"])
            return {**official, "candidate_ids": shown, "voucher_candidate_ids": [key for key in shown if key in vouchers],
                    "candidate_total": total, "candidate_total_exact": exact,
                    "more": official["more"] or total > len(shown) or not exact,
                    "ledger_correspondence": {"peer_id": peer, "source_id": proof["source_id"],
                        "member_path": proof["member_path"], "source_rows": list(proof["source_rows"]),
                        "witness_rows": [list(positions) for positions in proof["witness_rows"]],
                        "currency": proof["currency"], "amount": format(proof["amount"], ".2f")}}
        if official["reason"] == "no_scoped_event_proof" and not official["more"]:
            peers = {int(key) for key in official["candidate_ids"]} - {anchor_id}
            if len(peers) == 1 and (lead := trial_pair_comparison.account_pair_lead(case_id, {anchor_id, *peers}, journals)):
                return {**official, "reason": _ACCOUNT_MIRROR_REASON, "account_pair_lead": lead}
    if official["candidate_ids"] or official["status"] != "unknown" or not anchor.get("source_own_card"):
        return official
    if not product and (book_scope.active is not None or official["more"]):
        return official
    [origin] = _locators(case_id, [anchor["id"]], include_ledger=True) or [None]
    if origin and official["reason"] == "no_scoped_event_proof":
        journals = {} if source_cache is None else source_cache
        if cross := trial_pair_comparison.cross_source_card_candidates(case_id, anchor, origin, limit, source_cache=journals):
            result = {**official, **cross, "reason": _CARD_MIRROR_REASON if cross["candidate_ids"] else official["reason"]}
            proof, competition = None, {}
            if product:
                proof = trial_pair_comparison.cross_source_card_pair(case_id, anchor, origin, cross, source_cache=journals,
                                                                   competition=competition)
            elif cross["candidate_total_exact"] and cross["candidate_total"] == 1:
                ids = {int(anchor["id"]), int(cross["candidate_ids"][0])}
                pairs = trial_pair_comparison.canvas_ledger_pairs(case_id, ids, cross_source_only=True, source_cache=journals,
                                                                 competition=competition)
                if len(pairs) == 1:
                    [proof] = pairs
            if competition:
                result["source_competition"] = competition
            if proof and not event_resolution.members(case_id, proof["flow_ids"]):
                result["ledger_correspondence"] = {"peer_id": cross["candidate_ids"][0], "source_id": proof["source_id"],
                    "member_path": proof["member_path"], "source_rows": list(proof["source_rows"]),
                    "witness_rows": [list(rows) for rows in proof["witness_rows"]], "origins": proof["origins"],
                    "currency": proof["currency"], "amount": format(proof["amount"], ".2f")}
                if proof.get("support_origins"):
                    result["ledger_correspondence"]["support_origins"] = proof["support_origins"]
            return result
    if not product or not (known := _recorded_card_posting(anchor, origin)):
        return official
    receipt = db.q_raw("""select result_json,request_json from import_sessions
        where case_id=? and import_id=? and stage='done'""", [case_id, origin["source_id"]])
    scope_fields = [] if not receipt else (_review_table_summary(receipt[0]).get("mapping_evidence") or [])
    required = {"self_card": ("交易卡号", "explicit_identity_role"), "self_name": ("主户名", "explicit_identity_role"),
                "counter_account": ("交易对手账卡号", "exact_header_alias")}
    for field in scope_fields:
        role = field.get("field")
        if (role in required and field.get("member_path") == origin["member_path"]
                and str(field.get("header_row")) == origin["header_scope"]
                and required[role] == (field.get("column"), field.get("basis"))
                and str(field.get("candidate_count")) == "1"):
            required.pop(role)
    if required:
        return official
    direction, card, counter = known
    stamp = transaction_time.clock(anchor)
    if not counter or counter == card or stamp is None:
        return official
    # The peer's counter text must equal the anchor's explicitly recorded card.
    # Use raw fields on both sides. Equality here grants no identity relationship.
    peer_counter = "raw_payer_account" if direction == "out" else "raw_payee_account"
    clock = "trade_time_utc" if transaction_time.basis(anchor) == "utc" else "trade_time"
    possible = db.q_raw(f"""with anchor_clock as (select ?::timestamp stamp)
        select f.* from effective_visible_flows f cross join anchor_clock a
        join lateral (select min(r.source_row) source_row from flow_sources fs join import_records r
             on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
             where fs.case_id=f.case_id and fs.flow_id=f.id and fs.source_id=?
             and r.member_path=? and r.disposition='imported'
             and json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),
                                     '$.header_scope')=?) posting on posting.source_row is not null
        where f.case_id=? and f.id<>? and f.amount=? and f.amount>0 and f.currency=?
        and (f.trade_time_utc is null)=?
        and f.{clock} between a.stamp - interval '24 hours' and a.stamp + interval '24 hours'
        and f.raw_self_account<>? and f.source_own_card=? and f.{peer_counter}=?
        order by abs(date_diff('microsecond',a.stamp,f.{clock})),posting.source_row,f.id limit ?""",
        [stamp, origin["source_id"], origin["member_path"], origin["header_scope"],
         case_id, anchor["id"], anchor["amount"], anchor["currency"], clock == "trade_time",
         anchor["raw_self_account"], counter, card, limit + 1])
    if not possible:
        return official
    locators = {row["flow_id"]: row for row in _locators(case_id, (row["id"] for row in possible), include_ledger=True)}
    scope = ("source_id", "member_path", "header_scope")
    wanted = ("in" if direction == "out" else "out", counter, card)
    candidates = [str(row["id"]) for row in possible if (location := locators.get(row["id"]))
                  and all(location[key] == origin[key] for key in scope)
                  and _recorded_card_posting(row, location) == wanted]
    if not candidates:
        return {**official, "more": True} if len(possible) > limit else official
    try:
        original, _ = imports.get_source_file(case_id, origin["source_id"])
        original.close()
    except ServiceError as exc:
        if exc.status not in (404, 409):
            raise
        return official
    return {**official, "reason": _CARD_MIRROR_REASON, "candidate_ids": candidates[:limit],
            "more": official["more"] or len(possible) > limit}


def _outline(row, locator):
    own = row.get("self_account")
    owner = "payer" if own and own == row.get("payer_account") else "payee" if own and own == row.get("payee_account") else None
    counter = {"payer": "payee", "payee": "payer"}.get(owner)
    ledger = row.get("source_ledger") or {}
    identity = json.loads(locator.get("identity_evidence") or "{}")
    endpoints = identity.get("endpoints", {})
    own_fields = endpoints.get("self", {})
    counter_fields = endpoints.get(counter, {}) if counter else endpoints.get("counter", {})
    if not counter_fields and counter and locator.get("native_pair_contract"):
        # This closed bank format calls the column 交易对手账卡号. It cannot
        # distinguish an account from a card by the value alone.
        counter_fields = {"account": row.get("raw_" + counter + "_account"),
                          "card": "", "identifier_type": "account_or_card"}
    label = locator.get("counter_column") or ""
    if not counter_fields and counter and label.endswith(("账号", "帐号", "账卡号", "帐卡号")):
        counter_fields = {"account": row.get("raw_" + counter + "_account"),
                          "identifier_type": "account_or_card" if label.endswith("卡号") else "account"}
    card = own_fields.get("card") or row.get("self_source_card") or ledger.get("own_card")
    account = own_fields.get("account") if own_fields else row.get("raw_self_account")
    if locator.get("account_column") in {"交易卡号", "本方卡号"}:
        card, account = card or account, None
    counter_card = counter_fields.get("card")
    counter_account = counter_fields.get("account")
    excerpts = json.loads(locator.get("field_evidence") or "[]")
    remarks = {cell["raw"] for cell in excerpts if cell.get("role") == "remark" and cell.get("raw")}
    direction = locator.get("direction") or ledger.get("source_direction")
    book_direction, basis = _review_book_direction(row, identity, locator, direction, excerpts)
    if book_direction is None:
        book_direction, basis = _booked_direction(row, locator)
    precision, source_date = _review_time_precision(row, locator)
    return {
        "card": card,
        "account": account,
        "name": row.get("self_name") or (row.get(owner + "_name") if owner else None),
        "direction": direction,
        "book_direction": book_direction,
        "book_direction_basis": basis,
        # How a row counts whose direction is still asked. No proof, and no direction of the book.
        "provisional_direction": ({"payer": "out", "payee": "in"}.get(owner) if book_direction is None
                                  and locator.get("disposition") == "imported" and _asks_direction(locator) else None),
        "trade_time_precision": precision,
        "trade_time_source_date": source_date,
        "counter_card": counter_card,
        "counter_account": counter_account,
        "counter_kind": counter_fields.get("identifier_type"),
        "counter_column": label,
        "counter_name": (row.get(counter + "_name") if counter else ledger.get("counter_name")),
        "remark": next(iter(remarks)) if len(remarks) == 1 else None,
    }


def _decorate_rows(case_id, rows, roles):
    from .. import mirror_pairs
    locators = {entry["flow_id"]: entry for entry in _locators(case_id, rows, include_ledger=True)}
    # Two-ledger mirror pairs whose both records are in this view: the later
    # one renders light and both select together (ticket P0-1).
    if rows:
        present = {int(key) for key in rows}
        for pair in db.q_raw("select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=? and rule<>'pending' "
                             "and flow_id in (select unnest(?::bigint[]))", [case_id, sorted(present)]):
            row = rows.get(pair["flow_id"], rows.get(str(pair["flow_id"])))
            if row is not None and pair["peer_id"] in present:
                row["mirror_role"] = "kept" if pair["kept_id"] == pair["flow_id"] else "folded"
                # Which of a group folded by count is this record's own is not known.
                row["mirror_peer_id"] = None if pair["rule"] == mirror_pairs.GROUP_RULE else str(pair["peer_id"])
        # A same-side payment the user judged one: the later records render
        # light beside the kept one when two or more are in this view.
        folds = db.q_raw("select flow_id,kept_id from same_side_folds where case_id=? and kept_id in "
                         "(select kept_id from same_side_folds where case_id=? and flow_id in (select unnest(?::bigint[])))",
                         [case_id, case_id, sorted(present)])
        shown = defaultdict(set)
        for fold in folds:
            if fold["flow_id"] in present:
                shown[fold["kept_id"]].add(fold["flow_id"])
        for fold in folds:
            row = rows.get(fold["flow_id"], rows.get(str(fold["flow_id"])))
            if row is not None and len(shown[fold["kept_id"]]) > 1:
                row["same_side_role"] = "kept" if fold["kept_id"] == fold["flow_id"] else "folded"
                row["same_side_kept_id"] = str(fold["kept_id"])
    if any(entry.get("direction_asked_by") for entry in locators.values()):
        # The row named there may ask whose account the table is, or be answered: then this row's direction stands.
        asked = source_ledger.following(case_id)
        for flow_id, entry in locators.items():
            if str(flow_id) not in asked:
                entry["direction_asked_by"] = None
    _recorded_counter_columns(case_id, locators)
    time_precision.show_midnights(case_id, rows.values())
    for row in rows.values():
        row["review_roles"] = roles.get(row["id"], [])
        locator = locators.get(row["id"])
        row["review_fields"] = _outline(row, locator or {})
        row["review_original"] = (None if locator is None else
            {key: locator[key] for key in ("filename", "member_path", "sheet", "source_row")})


def _cards(rows, payer, payee):
    parties = {"payer": {}, "payee": {}}
    for row in rows.values():
        fields = row["review_fields"]
        row["review_cards"] = {}
        for side, subject in (("payer", payer), ("payee", payee)):
            if not subject:
                continue
            if row.get("self_account") == subject:
                account, card = fields.get("account"), fields.get("card")
            elif subject in (row.get("payer_account"), row.get("payee_account")):
                account = fields.get("counter_account") if fields.get("counter_kind") == "account" else None
                card = fields.get("counter_card")
            else:
                continue
            if not account and not card:
                continue
            options = parties[side]
            choice = options.setdefault((account, card), {"id": str(len(options)), "account": account, "card": card})
            row["review_cards"][side] = choice["id"]
    return {side: list(options.values()) for side, options in parties.items()}


def _wire_rows(rows):
    return [{**row, "id": str(row["id"])} for row in _ordered(rows.values())]


def _line_evidence(case_id, rows):
    canonical, funds = funds_projection.from_rows(case_id, rows)
    booked = funds_projection.transaction_fields(canonical)
    confirmed = {row["fact_event_id"] for row in canonical if row["fact_status"] == "confirmed"}
    members = event_resolution.members(case_id, [row["id"] for row in rows]) if confirmed else []
    ids = {member["flow_id"] for member in members if member["event_id"] in confirmed}
    proved = _ordered([row for row in rows if str(row["id"]) in ids])
    timed = [row for row in proved if row.get("trade_time")]
    stamps = [transaction_time.text(row["trade_time"]) for row in timed]
    # Do not place a date-only or unqualified observation ahead of a clock in
    # a different basis. The source dates remain available in each record.
    comparable = len({transaction_time.basis(row) for row in proved if row.get("trade_time")}) <= 1
    notes = [row.get("review_fields", {}).get("remark") for row in proved]
    summaries = [row.get("summary") for row in proved]
    times = [stamps[0], stamps[-1]] if stamps and comparable else []
    # A bound's midnight is stated where every payment there writes it out (_decorate_rows marks them).
    midnights = [day for day in dict.fromkeys(stamp[:10] for stamp in times)
                 if (there := [row for row, stamp in zip(timed, stamps) if stamp == f"{day} 00:00:00"])
                 and all(row.get("trade_time_utc") or day in row.get("written_midnights", ()) for row in there)]
    return funds, booked, {"times": times, **({"written_midnights": midnights} if midnights else {}),
                   "remarks": list(dict.fromkeys(filter(None, notes)))[:6],
                   "summaries": list(dict.fromkeys(filter(None, summaries)))[:6]}


def _line_totals(forward, reverse):
    """Both lines together, one currency at a time and as the lines count them; an unread amount leaves both sums unknown."""
    front, back = ({item["currency"]: item["amount"] for item in booked["amount_totals"]} for booked in (forward, reverse))
    totals = []
    for currency in sorted(front.keys() | back.keys()):
        sent, returned = front.get(currency, "0.00"), back.get(currency, "0.00")
        if sent is None or returned is None:
            totals.append({"currency": currency, "total": None, "net": None, "direction": None})
            continue
        sent, returned = Decimal(sent), Decimal(returned)
        totals.append({"currency": currency, "total": f"{sent + returned:.2f}", "net": f"{abs(sent - returned):.2f}",
                       "direction": "forward" if sent > returned else "reverse" if sent < returned else "balanced"})
    return totals


def _lines(case_id, forward, reverse):
    out, out_booked, out_details = _line_evidence(case_id, forward)
    incoming, in_booked, in_details = _line_evidence(case_id, reverse)
    return {"forward": out, "reverse": incoming,
            "booked": {"forward": out_booked, "reverse": in_booked},
            "annotations": {"forward": out_details, "reverse": in_details},
            "totals": _line_totals(out_booked, in_booked)}


def _evidence_locations(case_id, evidence):
    ids = {int(key) for item in evidence for key in item["evidence_row_ids"]}
    locations = {}
    for locator in _locators(case_id, ids) if ids else ():
        source = locator["source_id"]
        locations[str(locator["flow_id"])] = {
            **{key: locator[key] for key in ("filename", "sheet", "member_path", "source_row")},
            "download_url": (f"/api/v1/cases/{case_id}/sources/{source}/file"
                             if imports.source_is_available(case_id, source) else None),
        }
    for item in evidence:
        item["locations"] = [locations[key] for key in item["evidence_row_ids"] if key in locations]


def _clues(case_id, account, anchors, rows, role, *, product=False, calculated_target_ids=None):
    if not rows:
        return []
    party = "payer" if role == "source" else "payee"
    groups = {}
    for row in rows:
        groups.setdefault(row[party + "_account"], []).append(row)
    interval = trace_group_evidence.prepare(case_id, account, [*anchors, *rows], strict_source_clock=product)
    items = []
    for counter, entries in groups.items():
        incoming, outgoing = (entries, anchors) if role == "source" else (anchors, entries)
        details = trace_group_evidence.evidence(account, incoming, outgoing, interval, retain_scope=product)
        if calculated_target_ids is not None and details["conditional_group_share"] is not None:
            calculated_target_ids.update(row["id"] for row in entries)
        row = entries[0]
        items.append({"account": counter, "display_account": row.get(party + "_display_account"),
                      "name": row.get(party + "_name") or "", "ids": [str(entry["id"]) for entry in entries],
                      "anchor_ids": [str(entry["id"]) for entry in anchors],
                      "score": details["score"], "cnt": len(entries), "currency": details["currency"],
                      "total": details["observed_in" if role == "source" else "observed_out"],
                      "evidence": details})
    def rank(item):
        share = item["evidence"]["conditional_group_share"]
        # A forced contribution is more informative than a merely possible
        # one. Do not rank amounts across currencies, or treat unknown as zero.
        forced = share is not None and Decimal(share["min"]) > 0
        return forced, item["score"] if item["score"] is not None else -1

    ranked = sorted(items, key=rank, reverse=True)[:10]
    _evidence_locations(case_id, [item["evidence"] for item in ranked])
    return ranked


def _public_clues(suggestions):
    # The full interval proof stays with the case-bound review on the server.
    return {key: [{**item, "evidence": {name: value for name, value in item["evidence"].items()
                                       if name != "_range_record_ids"}} for item in items]
            for key, items in suggestions.items()}


def _add_recorded_destination(case_id, selections, rows, roles, *, source_cache=None):
    from . import trial_pair_comparison

    if any(not row.get("source_own_card") or row.get("source_ledger") for row in selections):
        return None
    destination = trial_pair_comparison.recorded_destination(
        case_id, {row["id"] for row in selections}, source_cache=source_cache)
    if destination is None:
        return None
    target = int(destination["debit"]["id"])
    cited = {target, *(int(bridge[key]) for bridge in destination["bridges"] for key in ("payer_id", "receiver_id")),
             *(int(item["id"]) for item in destination["other_credits"])}
    needed = cited - rows.keys()
    originals = db.q("""select * from effective_visible_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(needed)]) if needed else []
    if {row["id"] for row in originals} != needed:
        return None
    rows.update((row["id"], row) for row in originals)
    rows[target]["context_relation"] = "after"
    target_roles = roles.setdefault(target, [])
    if "target" not in target_roles:
        target_roles.append("target")
    return destination


def _unresolved_source_postings(case_id, locator, positions):
    return bool(db.q_raw("""select 1 from import_records
        where case_id=? and source_id=? and member_path=? and disposition='unresolved'
        and source_row in (select unnest(?::bigint[])) limit 1""",
        [case_id, locator["source_id"], locator["member_path"], list(positions)]))


def _bound_reported_rows(case_id, own, locator, postings, needed, *, source_anchor=False):
    """Keep every cited row bound to its current observation and original position."""
    position = locator["source_row"]
    account = own.get("raw_self_account")
    links = db.q_raw("""select r.source_row, s.flow_id from import_records r
        join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        where r.case_id=? and r.source_id=? and r.member_path=? and (r.disposition in ('imported','duplicate')
            or (? and r.source_row=? and r.disposition='non_monetary' and r.reason_code='zero_amount'))
        and r.source_row in (select unnest(?::bigint[]))""",
        [case_id, locator["source_id"], locator["member_path"], source_anchor, position, sorted(needed)])
    linked = {row["source_row"]: row["flow_id"] for row in links}
    ids = {flow_id: number for number, flow_id in linked.items()}
    if (len(links) != len(needed) or linked.keys() != needed or linked[position] != own["id"]
            or len(ids) != len(needed)):
        return None
    # Resolve these exact links before opening the effective projection. Joining
    # the original-record ledger to that expanded view makes the whole case a join input.
    active = db.q_raw("""select * from effective_visible_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, sorted(ids)])
    by_id = {row["id"]: row for row in active}
    if len(active) != len(ids) or by_id.keys() != ids.keys():
        return None
    by_position = {number: by_id[flow_id] for number, flow_id in linked.items()}
    locations = _locators(case_id, ids, include_ledger=True)
    if len(locations) != len(needed):
        return None
    for entry in locations:
        number = ids[entry["flow_id"]]
        row = by_position[number]
        if (entry["source_id"] != locator["source_id"] or entry["member_path"] != locator["member_path"]
                or entry["source_row"] != number or entry["header_scope"] != "1"
                or row["raw_self_account"] != account or row["currency"] != own["currency"]
                or transaction_time.basis(row) != "unqualified" or transaction_time.clock(row) != postings[number][0]):
            return None
        try:
            book = source_ledger.validate(entry["ledger_evidence"])
        except ValueError:
            return None
        kind = "ledger" if source_anchor and number == position else "financial"
        if (book["kind"] != kind or book["direction"] != postings[number][1]
                or book["source_currency"] != own["currency"] or book["row"]["self_account"] != account):
            return None

    return by_position


def _reported_debit(case_id, own, locator, physical, candidates, postings, rows, *, source_navigation=False):
    """Read the next original debit in a proved single-table source scope."""
    position = locator["source_row"]
    source_anchor = source_navigation and bool(own.get("source_ledger"))
    since, until = _reported_span(postings[position][0])
    debits = sorted((*_reported_span(stamp), number) for number, (stamp, side) in postings.items()
                    if side == "out" and _reported_span(stamp)[1] > since)
    if not debits:
        return None
    when, ends, target = debits[0]
    # A debit within the anchor's second or day, or within the first debit's, has no proved order.
    if when < until or sum(start < ends for start, _, _ in debits) != 1:
        return None
    def between(stamp):
        """Whether a posting may lie between the anchor and the first debit: its second or day overlaps them."""
        start, end = _reported_span(stamp)
        return end > since and start < ends

    if source_navigation and _unresolved_source_postings(case_id, locator,
            (number for number, (stamp, _) in postings.items() if between(stamp))):
        return None
    target_cells = {cell["column"]: cell for cell in physical[target]}
    counterparties = candidates.get("counter_account", ())
    if len(counterparties) != 1:
        return None
    peer_column = counterparties[0]["index"] + 1
    peer = target_cells.get(peer_column)
    account = own["raw_self_account"]
    if (not account or not peer or peer["kind"] != "text" or not peer["value"].strip()
            or not source_navigation and peer["value"].strip() != account
            or identity_field(table_import._norm(physical[1][peer_column - 1]["value"])) != "counter_account"):
        return None
    names = candidates.get("counter_name", ())
    name = target_cells.get(names[0]["index"] + 1) if len(names) == 1 else None
    other = [] if source_navigation else [number for number, (stamp, side) in postings.items() if number != position and side == "in"
             and between(stamp)]
    needed = {position, target, *other}
    by_position = _bound_reported_rows(case_id, own, locator, postings, needed, source_anchor=source_anchor)
    if by_position is None:
        return None
    debit = by_position[target]
    if (debit["self_account"] != debit["payer_account"]
            or (debit["raw_payee_account"] != peer["value"].strip() if source_navigation
                # The cell bears the own number (read above): one posting of the account, its other end blank (own_transfers).
                else debit["payee_account"] not in (None, "", debit["self_account"]))):
        return None
    for number, row in by_position.items():
        if row["id"] not in rows:
            relation = "same_time" if postings[number][0] == postings[position][0] else "after"
            rows[row["id"]] = {**db.clean(row), "context_relation": relation}
    cited = {number: {"id": str(row["id"]), "source_row": number} for number, row in by_position.items()}
    outcome = {"anchor": cited[position], "debit": {**cited[target],
        "counterparty_account": {"column": peer_column, "value": peer["value"]},
        "counterparty_name": ({"column": name["column"], "value": name["value"]}
                              if name and name["kind"] == "text" and name["value"].strip() else None)}}
    if source_navigation:
        return {**outcome, "financial_admission": False}

    upper = None
    amounts = candidates.get("amount", ())
    if len(amounts) == 1:
        [amount] = amounts
        column = amount["index"] + 1
        selected = []
        for number in (position, target):
            cells = {cell["column"]: cell for cell in physical[number]}
            cell = cells.get(column)
            if not cell or cell["kind"] not in {"text", "number"}:
                break
            value, issue = table_import._money(cell["value"], amount)
            row = by_position[number]
            if issue or value != row["amount"] or (units := trace_group_evidence._positive_units(value)) is None:
                break
            stamp, side = postings[number]
            selected.append({"flow_id": row["id"], "source_row": number, "clock": stamp,
                             "direction": side, "units": units})
        if len(selected) == 2:
            bound = trace_group_evidence.selected_order_upper_bound(selected, own["currency"])
            upper = {"amount": bound["joint_upper"], "currency": bound["currency"], "amount_column": column,
                     "header_declares_unit": amount["unit"] != "元/默认基础单位"}

    return {**outcome, "other_credits": [cited[number] for number in other],
            "conditional_upper": upper, "actual_share": None}


# The exact standalone bank feedback layout can be read without a cell grid.
_BANK_CSV_TRACE_FIELDS = ("self_account", "trade_time", "direction", "counter_account", "currency", "status")
_SECOND, _DAY = timedelta(seconds=1), timedelta(days=1)


def _reported_span(stamp):
    """[start, end) of a reported clock read to the second; a no-offset midnight spans its day."""
    start = stamp.replace(microsecond=0)
    return start, start + (_DAY if stamp.time() == time.min else _SECOND)


def _bank_csv_verified_zero(ledger_evidence, original_amount, account, currency, side, stamp):
    if not side:
        return False
    amount, issue = table_import._money(original_amount, {"factor": Decimal(1)})
    if issue or amount is None or not amount.is_zero():
        return False
    try:
        ledger = source_ledger.validate(ledger_evidence)
    except ValueError:
        return False
    row = ledger["row"]
    return (ledger["kind"] == "ledger" and ledger["header_scope"] == 1 and not ledger["issues"]
            and Decimal(ledger["signed_amount"]).is_zero() and ledger["source_currency"] == currency
            and ledger["direction"] == side and row["self_account"] == account
            and row["trade_time_utc"] is None and row["trade_time"] == stamp.isoformat(sep=" "))


def _bank_csv_zero_scale_conflicts(stream, locator, document, zeros, comparisons, case_id):
    if not zeros:
        return []
    from .. import table_movement_units, unit_statement_reading

    # A registered single table shares its declared scale unless an original
    # row has a documentary assignment. Recheck those with the importer's
    # actual scope rules, even if the normalized value in the journal is zero.
    # Read the original's unit statements as its source was committed: by the
    # unit-statement reading only when the source records it (R1).
    stored = db.q_raw("select readings_json from import_sources where case_id=? and source_id=?",
                      [case_id, locator["source_id"]])
    readings = json.loads(stored[0]["readings_json"] or "{}") if stored else {}
    read = {policy: version for version, policy in unit_statement_reading.POLICIES.items()}.get(
        readings.get(unit_statement_reading.RECEIPT_KEY), 0)
    with unit_statement_reading.reading(read):
        if not any(table_movement_units._statement(cell) for row in (zeros | comparisons).values() for cell in row):
            return []
        stream.seek(0)
        with import_originals.csv_original_records(stream, locator["encoding"], document, locator["parser_version"]) as records:
            physical = list(records)
        candidates = table_import._candidates(physical[0], locator["parser_version"])
        claims = table_movement_units.collect(physical, 0, candidates, locator["parser_version"], (), None,
                                              single_sheet=True, signed_contract=None, endpoint_notes={})

        def factor(number, row):
            resolved, issue, _ = table_movement_units.apply(claims, 1, number, row, candidates)
            amounts = resolved.get("amount", ())
            return amounts[0]["factor"] if not issue and len(amounts) == 1 else None

        scales = {factor(number, row) for number, row in comparisons.items()}
        if len(scales) != 1 or None in scales:
            return list(zeros)
        [common] = scales
        return [number for number, row in zeros.items() if factor(number, row) != common]


def _scan_bank_csv_destination(stream, locator, document, dispositions, columns, account, currency, anchor_clock, *,
                               zero_evidence, case_id):
    from . import trial_pair_comparison as bank

    position, last = locator["source_row"], document["source_rows"]
    if zero_evidence:
        headings = document["columns"]
        amount_column = headings.index(bank._BANK32_ROLE_HEADINGS["amount"])
        posting_columns = [headings.index(label) for label in feedback_import.COLUMNS]
    book_col, clock_col, dir_col, peer_col, currency_col, status_col = (
        columns[field] for field in _BANK_CSV_TRACE_FIELDS)
    # Do not recover an order within one originally reported second. A midnight
    # without an offset may be a dropped time of day (time_precision.of): such a
    # record spans its day and orders against no other record of it.
    since, until = _reported_span(anchor_clock)
    uncertain, nearest, later, day_tied = [], [], [], []
    zero_rows, nearest_rows = {}, {}
    earliest, matched, anchor_row = None, 0, None

    with import_originals.csv_original_records(stream, locator["encoding"], document, locator["parser_version"]) as records:
        header = next(records)
        number = 1
        for number, row in enumerate(records, 2):
            if number > last:
                return None
            disposition = dispositions.get(number)
            if not any(cell.strip() for cell in row):
                continue
            if disposition == ("non_transaction", "feedback_only"):
                continue
            if len(row) != len(header):
                return None
            if source_transaction_status.explicitly_failed(row[status_col]):
                continue

            raw_account = row[book_col].strip()
            row_currency = bank._feedback_currency(row[currency_col].strip())
            known_book = bool(bank._ACCOUNT_DIGITS.fullmatch(raw_account) and raw_account.strip("0"))
            known_currency = row_currency in table_import._ISO_CURRENCIES
            if (known_book and raw_account != account) or (known_currency and row_currency != currency):
                continue
            in_scope = raw_account == account and row_currency == currency
            matched += int(in_scope)
            stamp = bank._bank32_clock(row[clock_col])
            if stamp is None:
                uncertain.append((None, number))
                continue
            ordered_clock, ends = _reported_span(stamp)
            if ends <= since:
                continue
            side = bank._feedback_direction(row[dir_col])
            if (in_scope and number != position and (zero := zero_evidence.get(number))
                    and _bank_csv_verified_zero(zero, row[amount_column], account, currency, side, stamp)
                    and bank._bank32_posting_text([row[i].strip() for i in posting_columns], literal_failure_only=True)):
                zero_rows[number] = (ordered_clock, row)
                continue
            active = disposition is not None and disposition[0] in {"imported", "duplicate"}
            if not in_scope or not active or not side:
                uncertain.append((ordered_clock, number))
                continue
            if number == position:
                if side != "in" or stamp != anchor_clock:
                    return None
                anchor_row = row
            if side != "out":
                continue
            if ordered_clock < until and _DAY in (ends - ordered_clock, until - since):
                day_tied.append((number, ends - ordered_clock))
                continue
            later.append((ordered_clock, ends, number))
            if earliest is None or ordered_clock < earliest:
                earliest, nearest, nearest_rows = ordered_clock, [], {}
            if ordered_clock == earliest:
                nearest.append((number, stamp, row[peer_col], header[peer_col]))
                nearest_rows[number] = row

    if number != last or anchor_row is None:
        return None
    # The first later outflow ends with its second, or with its day when it has no proved time of day.
    first_end = max((ends for clock, ends, _ in later if clock == earliest), default=None)
    tied = [n for clock, _, n in later if first_end - earliest == _DAY and clock < first_end] if later else []
    tied = tied if len(tied) > 1 else []
    blockers = [n for clock, n in uncertain if clock is None or earliest is None or clock < first_end]
    relevant_zeros = {n: row for n, (clock, row) in zero_rows.items() if earliest is None or clock < first_end}
    blockers.extend(_bank_csv_zero_scale_conflicts(
        stream, locator, document, relevant_zeros, {position: anchor_row, **nearest_rows}, case_id))
    if earliest == since:
        blockers.append(position)
    spans = {n: ends - clock for clock, ends, n in later} | dict(day_tied)
    unordered = [*(n for n, _ in day_tied), *tied]
    days = {"only": bool(unordered) and not blockers, "rows": sorted(n for n in unordered if spans[n] == _DAY),
            "anchor": until - since == _DAY and bool(day_tied)}
    return matched, nearest, [*blockers, *unordered], days


def _bank_csv_source_destination(case_id, own, locator, rows):
    from . import book_scope, trial_pair_comparison as bank

    archive = locator["suffix"] in rar_archive.ARCHIVE_SUFFIXES
    if archive:
        if (locator["parser_version"] != table_import.BANK_SOURCE_EVIDENCE_ARCHIVE_PROFILE
                or not locator["member_path"].lower().endswith(".csv")):
            return None
    elif not bank._bank32_csv_origin(locator):
        return None
    account, currency = own["raw_self_account"], own["currency"]
    anchor_clock = transaction_time.clock(own)
    if (not bank._ACCOUNT_DIGITS.fullmatch(account or "") or not account.strip("0")
            or own["self_account"] != own["payee_account"] or currency not in table_import._ISO_CURRENCIES
            or anchor_clock is None or locator["header_scope"] != "1"):
        return None
    document, evidence = _original_layout(case_id, locator)
    last = document.get("source_rows")
    supported = (document.get("mode") == "B" and tuple(document.get("columns", ())) == feedback_import.COLUMNS
                 if archive else bank._bank32_layout(locator, document))
    if (not supported or document.get("header_rows") != [1]
            or type(last) is not int or not 1 < locator["source_row"] <= last <= bank._BANK32_REFERENCE_ROWS
            or not bank._bank32_registered_roles(
                document["columns"], evidence, locator["member_path"], required=_BANK_CSV_TRACE_FIELDS)):
        return None
    columns = {field: document["columns"].index(bank._BANK32_ROLE_HEADINGS[field])
               for field in _BANK_CSV_TRACE_FIELDS}
    try:
        original = imports._registered_original(case_id, locator["source_id"])
        if (original["active_batch_id"] is None or original["sha256"] != locator["sha256"]
                or original["size_bytes"] > bank._REFERENCE_SCAN_BYTES
                or not archive and locator["member_sha256"] != locator["sha256"]):
            return None
        if archive:
            # A flow can represent duplicate imports. Its default locator alone
            # does not establish which bank statement the user is following.
            origins = db.q_raw("""select m.sha256, m.size_bytes from flow_sources fs
                join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
                where fs.case_id=? and fs.flow_id=? and r.disposition in ('imported','duplicate') limit 2""",
                [case_id, own["id"]])
            if (len(origins) != 1 or origins[0]["sha256"] != locator["member_sha256"]
                    or not 0 < origins[0]["size_bytes"] <= bank._REFERENCE_SCAN_BYTES):
                return None
        records = db.q_raw("""select source_row, disposition, reason_code, record_key,
            case when disposition='non_monetary' and reason_code='zero_amount'
                 then json_extract_string(details_json, '$.source_ledger_evidence') end zero_ledger
            from import_records
            where case_id=? and source_id=? and member_path=? and source_row between 2 and ?""",
            [case_id, locator["source_id"], locator["member_path"], last])
        dispositions = {row["source_row"]: (row["disposition"], row["reason_code"]) for row in records}
        if len(dispositions) != last - 1 or len(records) != len(dispositions):
            return None
        zero_evidence = {}
        if not archive and book_scope.active is None and bank._bank32_registered_roles(
                document["columns"], evidence, locator["member_path"], required=("amount",)):
            zero_evidence = {row["source_row"]: row["zero_ledger"] for row in records if row["zero_ledger"]
                             and row["record_key"] == table_import.record_key(
                                 locator["member_path"], locator["member_sha256"], row["source_row"])}
        stream = (imports.get_source_member_file(case_id, locator["source_id"], locator["member_path"])[0]
                  if archive else imports._source(original, snapshot=True))
        with stream:
            if archive:
                if file_digest(stream, "sha256").hexdigest() != locator["member_sha256"]:
                    return None
                stream.seek(0)
            found = _scan_bank_csv_destination(stream, locator, document, dispositions, columns,
                                               account, currency, anchor_clock, zero_evidence=zero_evidence,
                                               case_id=case_id)
    except ServiceError as error:
        if error.status not in (404, 409):
            raise
        return None
    except (OSError, ValueError, StopIteration, csv.Error):
        return None
    if found is None:
        return None

    matched, nearest, blockers, days = found
    position = locator["source_row"]
    scope = {
        "member_path": locator["member_path"], "first_row": 2, "last_row": last,
        "matching_rows": matched, "anchor_row": position, "clock_column": columns["trade_time"] + 1,
        **({"source_sha256": locator["sha256"], "member_sha256": locator["member_sha256"]} if archive else {}),
        "source_columns": sorted(index + 1 for index in columns.values()),
        "financial_admission": False,
    }
    supports_allowed = not archive and book_scope.active is None
    preferred = tuple(number for number, *_ in nearest)

    def pending(positions, days=None):
        if not supports_allowed:
            return None
        positions = sorted(set(positions))
        details = {} if days is None else {"time_of_day_unknown_rows": days["rows"][:bank._REFERENCE_EXAMPLES],
                                           "anchor_time_of_day_unknown": days["anchor"]}
        return {"source_recorded_destination_pending": {
            **scope, "reason": "time_of_day_order_unknown" if days and days["only"] else "clock_or_source_role_competition",
            "full_coverage_verified": True,
            "physical_source_rows": positions[:bank._REFERENCE_EXAMPLES], "position_count": len(positions), **details}}

    if blockers:
        return pending([*blockers, *preferred], days)
    if not nearest:
        return None

    origins = (position,)
    if supports_allowed:
        same_member = db.q_raw("""select r.source_row from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id=? and fs.source_id=? and r.member_path=?
              and r.disposition in ('imported','duplicate') order by r.source_row""",
            [case_id, own["id"], locator["source_id"], locator["member_path"]])
        origins = tuple(row["source_row"] for row in same_member)

    # A single ordinary source row keeps its existing streaming path.
    # Re-open the full role-aware journal only for competing locations.
    if len(origins) != 1 or len(preferred) > 1:
        journal = bank._active_bank32_journal(case_id, locator) if supports_allowed else None
        if not journal or position not in origins:
            return pending(preferred)
        proofs = bank._registered_card_supplements(case_id, journal, (origins, preferred))
        if len(origins) > 1 and proofs.get(origins) != own["id"]:
            return pending([*origins, *preferred])
        if len(preferred) > 1:
            flow_id = proofs.get(preferred)
            [registered] = _locators(case_id, [flow_id], include_ledger=True) if flow_id is not None else [None]
            if (not registered or registered["source_id"] != locator["source_id"]
                    or registered["member_path"] != locator["member_path"] or registered["source_row"] not in preferred):
                return pending(preferred)
            nearest = [row for row in nearest if row[0] == registered["source_row"]]

    [(target, stamp, peer, peer_heading)] = nearest
    postings = {position: (anchor_clock, "in"), target: (stamp, "out")}
    bound = _bound_reported_rows(case_id, own, locator, postings, set(postings))
    if bound is None:
        return pending(preferred)
    debit = bound[target]
    if (debit["self_account"] != debit["payer_account"] or debit["raw_payee_account"] != peer.strip()
            or debit["amount"] <= 0):
        return pending(preferred)
    rows.setdefault(debit["id"], {**db.clean(debit), "context_relation": "after"})
    return {"source_recorded_destination": {
        **scope,
        "anchor": {"id": str(own["id"]), "source_row": position,
                   **({"support_rows": list(origins)} if len(origins) > 1 else {})},
        "debit": {"id": str(debit["id"]), "source_row": target,
                  **({"support_rows": list(preferred)} if len(preferred) > 1 else {}),
                  "counterparty_account": {"column": columns["counter_account"] + 1, "value": peer,
                                          "heading": peer_heading}},
        "basis": "同一本方账号、同币种，按该表原报交易时钟严格在后的第一笔已记录出账。",
    }}


def _recorded_destination_in_source(case_id, own, rows, *, allow_absence, source_navigation=False, ordinary=False):
    """Use a bounded active table for a source-level destination, independently of fund attribution."""
    if transaction_time.basis(own) != "unqualified":
        return {}
    locators = _locators(case_id, [own["id"]], include_ledger=True)
    if len(locators) != 1:
        return {}
    [locator] = locators
    workbook = locator["suffix"] == ".xlsx"
    if not source_navigation and (locator["suffix"] == ".csv" or not ordinary and locator["suffix"] in rar_archive.ARCHIVE_SUFFIXES):
        if destination := _bank_csv_source_destination(case_id, own, locator, rows):
            return destination
    if source_navigation and not workbook:
        return {}
    if workbook:
        prefix, _, index = locator["member_path"].rpartition("/")
        if (prefix != "worksheets" or len(index) != 4 or not index.isascii() or not index.isdecimal()
                or not 1 <= int(index) <= table_import.MAX_SHEETS or not locator["sheet"]
                or table_import.xlsx_member_digest(locator["sha256"], int(index), locator["sheet"]) != locator["member_sha256"]):
            return {}
    if not source_navigation and (
            workbook and locator["parser_version"] in {table_import.BANK_FEEDBACK39_TRIAL_PROFILE, *table_import.BANK_FEEDBACK39_WORKBOOK_PROFILES,
                                                        table_import.VOUCHER_REFERENCE_PROFILE,
                                                        table_import.UNIFORM37_WORKBOOK_PROFILE}
            or locator["suffix"] == ".csv" and locator["member_path"] == "table.csv"
               and locator["parser_version"] == table_import.BANK_SOURCE_PROFILE):
        from . import bank_recorded_destination
        if native := bank_recorded_destination.read(case_id, own, locator, rows, workbook=workbook):
            return native
    if ordinary:
        # The ordinary card may consume the closed bank layouts above. The
        # generic source-navigation and archive paths keep their own scope.
        return {}
    if not workbook and (not allow_absence or locator["suffix"] != ".csv" or locator["member_path"] != "table.csv"
          or locator["member_sha256"] != locator["sha256"]):
        return {}
    document, _ = _original_layout(case_id, locator)
    last = document.get("source_rows")
    position = locator["source_row"]
    if (document.get("header_rows") != [1] or type(last) is not int
            or not 1 < position <= last <= import_layout_trial._MAX_SOURCE_ROWS
            or workbook and (document.get("sheet") != locator["sheet"] or document.get("mode") != "B")):
        return {}
    positions = set(range(1, last + 1))
    try:
        source = imports._registered_original(case_id, locator["source_id"])
        if (source["active_batch_id"] is None or source["sha256"] != locator["sha256"]
                or source["size_bytes"] > import_layout_trial._MAX_FILE_BYTES):
            return {}
        physical = _original_cells(imports._source(source, snapshot=True), locator, document, (), positions,
                                   for_layout=True)
    except ServiceError as error:
        if error.code not in {"import_not_found", "source_changed", "source_missing", "unsafe_upload_storage"}:
            raise
        return {}
    if physical.keys() != positions:
        return {}
    profile = locator["parser_version"]
    from . import import_verbatim_money, trial_pair_comparison

    if import_verbatim_money.has_later_header({number: physical[number] for number in range(2, last + 1)}, profile):
        return {}
    header = [cell["value"] for cell in physical[1]]
    headings = [table_import._norm(value) for value in header]
    if any(map(trace_group_evidence.names_a_zone, header)):
        return {}
    candidates = table_import._candidates(header, profile)
    if source_navigation:
        # The explicitly named book has its own role. A recognised query
        # input from this layout is not another book or its replacement.
        candidates["self_account"] = [entry for entry in candidates.get("self_account", ())
                                      if entry["basis"] != "uniform_query_owner"]
    status_columns = [index for index, heading in enumerate(headings) if heading == source_transaction_status.COLUMN]
    if source_navigation and len(status_columns) > 1:
        return {}
    fields = ("self_account", "currency", "direction", "trade_time")
    if any(len(candidates.get(field, ())) != 1 for field in fields) or candidates.get("time_part"):
        return {}
    columns = [candidates[field][0]["index"] for field in fields]
    if len(set(columns)) != len(fields):
        return {}
    if workbook and identity_field(headings[columns[0]]) != "self_account":
        return {}
    clock_name = table_import._header_parts(header[columns[-1]], profile)[0]
    if table_import._source_time_role(clock_name) != "transaction":
        return {}
    account = own.get("raw_self_account") or own.get("self_account")
    currency = own.get("currency")
    anchor_clock = transaction_time.clock(own)
    subledger_columns = [i for i, heading in enumerate(headings)
                         if workbook and heading in {"子账户序号", "子账户账号", "子账户号", "子账号"}]
    anchor_subledger = tuple(physical[position][i]["value"].strip() for i in subledger_columns
                             if i < len(physical[position]))
    account_digits = trial_pair_comparison._ACCOUNT_DIGITS
    postings = {}
    for number in range(2, last + 1):
        values = [cell["value"].strip() for cell in physical[number]]
        if not any(values):
            continue
        has_extra_values = len(values) > len(header) and (not workbook or any(values[len(header):]))
        if max(columns) >= len(values) or has_extra_values or not values[columns[0]]:
            return {}
        row_account, raw_currency, direction, raw_clock = (values[index] for index in columns)
        if workbook and (physical[number][columns[0]]["kind"] != "text"
                         or not account_digits.fullmatch(row_account) or not row_account.strip("0")):
            return {}
        if row_account != account:
            continue
        row_currency = table_import._CURRENCY.get(raw_currency, raw_currency.upper())
        if row_currency not in table_import._ISO_CURRENCIES:
            return {}
        if row_currency != currency:
            continue
        if source_navigation and any(index < len(values) and source_transaction_status.explicitly_failed(values[index])
                                 for index in status_columns):
            continue
        if subledger_columns:
            subledger = tuple(values[i] for i in subledger_columns if i < len(values))
            if (len(subledger) != len(subledger_columns) or subledger != anchor_subledger
                    or any(physical[number][i]["kind"] != "text" or not account_digits.fullmatch(values[i])
                           or not values[i].strip("0") for i in subledger_columns)):
                return {}
        side = table_import._enum(direction)
        stamp = table_import._time(raw_clock)
        if (stamp is None or not table_import._TRADE_DATED_SECONDS.search(raw_clock)
                or side not in table_import._IN | table_import._OUT):
            return {}
        postings[number] = stamp, "in" if side in table_import._IN else "out"
    if postings.get(position) != (anchor_clock, "in"):
        return {}
    scope = {"member_path": locator["member_path"], "first_row": 2, "last_row": last,
             "matching_rows": len(postings), "anchor_row": position, "clock_column": columns[-1] + 1}
    if workbook:
        reported = _reported_debit(case_id, own, locator, physical, candidates, postings, rows,
                                   source_navigation=source_navigation)
        if reported:
            field = "source_recorded_destination" if source_navigation else "reported_destination"
            if source_navigation:
                scope["source_columns"] = sorted({index + 1 for index in (*columns, *subledger_columns, *status_columns)}
                                                 | {reported["debit"]["counterparty_account"]["column"]})
            return {field: {**scope, **reported}}
    if not allow_absence:
        return {}
    # A debit within the anchor's reported second, or within a day either has
    # without a proved time of day, may follow it. This card needs a strict earlier boundary.
    since = _reported_span(anchor_clock)[0]
    same_or_later = {number: side for number, (stamp, side) in postings.items() if _reported_span(stamp)[1] > since}
    if "out" in same_or_later.values():
        return {}
    # The workbook journal can carry a conflict the literal direction cell
    # alone cannot settle, for example a populated opposing amount column.
    if workbook and _unresolved_source_postings(case_id, locator, same_or_later):
        return {}
    return {"recorded_destination_absence": scope}


def read(case_id, canvas_id, anchor_id, count, first, context_reader, *, overview_reference=False, product=False):
    from . import book_scope

    ordinary = not product and book_scope.active is None
    anchor = first["anchor"]
    by_side = {first["side"]: first}
    for side in ("payer", "payee"):
        if side not in by_side and anchor.get(side + "_account"):
            by_side[side] = context_reader(anchor_id, count, side, case_id, for_review=True)
    rows, roles = {anchor_id: anchor}, {}
    suggestions = {"sources": [], "targets": []}
    principal = {}
    recorded_scope = {}
    limited_principal_targets = ()
    reasons = set()
    for side, view in by_side.items():
        role = "source" if side == "payer" else "target"
        relation = "before" if role == "source" else "after"
        direction = "in" if role == "source" else "out"
        reasons.update(view["ordering"]["reasons"])
        for row in view["rows"]:
            rows.setdefault(row["id"], row)
        own = view["_own_entry"]
        account = view["account"]
        source_fact = anchor.get("source_ledger")
        if (product and not overview_reference and role == "target" and account == anchor["self_account"]
                and source_fact and source_fact["economic_effect"] == "no_movement" and source_fact["direction"] == "in"):
            recorded_scope = _recorded_destination_in_source(case_id, anchor, rows, allow_absence=False,
                                                              source_navigation=True)
        if not own or anchor.get("source_ledger"):
            principal[role] = {"status": "unknown", "reasons": ["own_ledger_anchor_missing"]}
            continue
        neighbors = ledger_navigation.neighbors(case_id, account, own, role, count, own_entry=own)
        reasons.update(neighbors["reasons"])
        matching = []
        for row in neighbors["rows"]:
            row.update(dir=direction, context_relation=relation)
            matching.append(row)
            # Preserve posted raw/derived fields, attaching the proved relation
            # for this side rather than the other ledger's nearby timestamp.
            rows.setdefault(row["id"], row)["context_relation"] = relation
            roles.setdefault(row["id"], []).append(role)
        calculated_targets = None
        if not overview_reference:
            result = principal_evidence.tracking_result(case_id, account, own, matching, role, own_entry=own)
            principal[role] = result
            if product and role == "target" and result["status"] == "limited" and result.get("targets") == []:
                calculated_targets = set()
        suggestions[role + "s"] = _clues(case_id, account, [own], matching, role, product=product,
                                         calculated_target_ids=calculated_targets)
        if (product or ordinary) and not overview_reference and role == "target" and own["id"] == anchor_id:
            recorded_scope = _recorded_destination_in_source(
                case_id, own, rows, allow_absence=not matching and neighbors["status"] == "ok", ordinary=ordinary)
        if calculated_targets is not None:
            limited_principal_targets = {row_id for row_id, row_roles in roles.items()
                                         if row_id != anchor_id and "target" in row_roles} - calculated_targets

    if overview_reference:
        return suggestions

    journals = {}
    pair = pair_review(case_id, anchor, product=product, source_cache=journals)
    additional = [int(key) for key in pair["candidate_ids"] if int(key) not in rows]
    if additional:
        neighbors = db.q("""select * from effective_visible_flows
            where case_id=? and id in (select unnest(?::bigint[])) order by id""", [case_id, additional])
        source_ledger.decorate(case_id, neighbors)
        for row in neighbors:
            row["context_relation"] = "same_transaction" if pair["status"] == "confirmed" else "pair_candidate"
            rows[row["id"]] = row
    for key in pair["candidate_ids"]:
        candidate = rows.get(int(key))
        if candidate is not None and pair["status"] == "confirmed" and candidate["id"] != anchor_id:
            candidate.update(event_state="confirmed", event_id=anchor.get("event_id"),
                             context_group=anchor.get("context_group"), context_relation="same_transaction")
    mirror_groups = _mirror_groups(case_id, rows, anchor_id)
    from .. import same_side_pairs
    same_side_groups = same_side_pairs.groups_for_rows(case_id, [int(key) for key in rows])

    accounts = [anchor[key] for key in ("payer_account", "payee_account") if anchor.get(key)]
    undated = db.q("""with accounts as (select unnest(?::varchar[]) account)
        select * from effective_visible_flows where case_id=? and trade_time is null and trade_time_utc is null
        and (payer_account in (select account from accounts) or payee_account in (select account from accounts)
             or self_account in (select account from accounts)) order by id limit ?""",
        [accounts, case_id, 2 * count + 1])
    if len(undated) > 2 * count:
        reasons.add("undated_context_limit")
    else:
        source_ledger.decorate(case_id, undated)
        for row in undated:
            row["context_relation"] = "unordered"
            rows.setdefault(row["id"], row)

    destination = (_add_recorded_destination(case_id, [anchor], rows, roles, source_cache=journals)
                   if product and pair.get("ledger_correspondence") else None)
    _decorate_rows(case_id, rows, roles)
    anchor["context_relation"] = "anchor"

    payer, payee = anchor.get("payer_account"), anchor.get("payee_account")
    selected = {str(anchor_id), *(pair["candidate_ids"] if pair["status"] == "confirmed" else [])}
    forward = [row for row in rows.values() if not row.get("source_ledger") and str(row["id"]) in selected]
    reverse = []
    directional_funds = _lines(case_id, forward, reverse)

    cards = _cards(rows, payer, payee)
    # Bind the card to the whole canvas under the opening read lock. The
    # anchor itself may be a ledger row that has never been on this canvas.
    membership = canvas_membership(case_id, canvas_id)
    token = _issue(case_id, canvas_id, anchor_id, first["analysis_revision"], rows, forward, reverse,
                   membership=membership, trace_cards=suggestions, limited_principal_targets=limited_principal_targets)
    return {**{key: value for key, value in first.items() if key != "_own_entry"},
            "membership_digest": membership,
            "anchor": {**anchor, "id": str(anchor_id)},
            "rows": _wire_rows(rows),
            "ordering": {"status": "partial" if reasons else "ok", "reasons": sorted(reasons)},
            "suggestions": _public_clues(suggestions),
            "mirror_groups": mirror_groups, "same_side_groups": same_side_groups,
            "review": {"token": token, "directional_funds": directional_funds, "pair": pair, "principal": principal,
                       "cards": cards, **({"recorded_destination": destination} if destination else {}),
                       **recorded_scope}}


def _edge_members(case_id, canvas_id, left, right, ids):
    # The relation is the drawn one: a counterparty known by name only ends it at that name's leaf (F37).
    rows = db.q(f"""select f.* from effective_visible_flows f join tracked_flows t
        on t.case_id=f.case_id and t.flow_id=f.id
        join ({counterparty.leaf_source("select * from effective_visible_flows where case_id=?")}) drawn on drawn.id=f.id
        where f.case_id=? and t.canvas_id=? and drawn.payer_account=? and drawn.payee_account=?
        and f.id in (select unnest(?::bigint[])) order by f.id""", [case_id, case_id, canvas_id, left, right, ids])
    if len(rows) != len(set(ids)):
        raise HTTPException(409, "所选关系已变更，请刷新图谱后重新打开核对")
    source_ledger.decorate(case_id, rows)
    return rows


def _counted_elsewhere(case_id, canvas_id, rows, ids):
    """``ids``, once each is shown to state a payment that a record of another relation on this canvas states too.

    Which of the two relations counts it depends on what is drawn (a window or filter can hide one), so
    the canvas says that; a claim its records do not bear out is refused."""
    if not ids:
        return frozenset()
    drawn, params = canvas_totals.records(case_id, canvas_id)
    stated = db.q_raw(f"""with payments as ({canvas_totals.PAYMENTS}), drawn as (
            select f.id,f.payer_account,f.payee_account,p.payment from ({drawn}) f join payments p on p.flow_id=f.id)
        select distinct a.id from drawn a join drawn b on b.payment=a.payment
            and (b.payer_account is distinct from a.payer_account or b.payee_account is distinct from a.payee_account)
        where a.id in (select unnest(?::bigint[]))""", [case_id, case_id, *params, ids])
    if not set(ids) <= rows.keys() & {row["id"] for row in stated}:
        raise HTTPException(409, "所选关系已变更，请刷新图谱后重新打开核对")
    return frozenset(ids)


def _mirror_groups(case_id, rows, anchor_id=None):
    """Same-pair groups for the modal (P0-2): undecided groups touching the
    rows, and decided ones that include the anchor, the pair a rule folded the
    anchor into among them (answered "same" by the rule, so the user can tell
    it apart), and each standing answer of the user about a pair holding the
    anchor that no listed group holds (so it can be seen and answered again).
    Members of a group that can be answered as a whole join the row set. A
    group with more than one candidate pair also carries the first page of its
    pairs, each with its two original records, so the user can name the pair
    a voucher supports; an oversized group is offered only that way (open PR
    review 7). The anchor's own question brings those like it between its two
    books, to be answered with it (mirror_couple_card)."""
    from .. import mirror_couple_card, mirror_pairs
    groups = [group for group in mirror_pairs.groups_for_rows(case_id, [int(key) for key in rows])
              if group["verdict"] is None or anchor_id is not None and str(anchor_id) in group["member_ids"]]
    if anchor_id is not None:
        # What this record may be one with is asked once the other's own question is answered: that one is shown.
        held = {group["group_key"] for group in groups}
        groups += [group for group in mirror_pairs.questions_before(case_id, [int(anchor_id)]) if group["group_key"] not in held]
        groups += mirror_pairs.rule_groups(case_id, [int(anchor_id)])
        held = [set(group["member_ids"]) for group in groups]
        groups += [group for group in mirror_pairs.fact_groups(case_id, [int(anchor_id)])
                   if not any(set(group["member_ids"]) <= members for members in held)]
    extra = sorted({int(key) for group in groups if not group["oversize"] for key in group["member_ids"]}
                   - {int(key) for key in rows})
    if extra:
        members = db.q("""select * from effective_visible_flows
            where case_id=? and id in (select unnest(?::bigint[])) order by id""", [case_id, extra])
        source_ledger.decorate(case_id, members)
        for row in members:
            row["context_relation"] = "pair_candidate"
            rows[row["id"]] = row
    for group in groups:
        if group["verdict"] in (None, "separate") and (
                group["oversize"] or len(group["payer_ids"]) > 1 or len(group["payee_ids"]) > 1):
            anchor = anchor_id if anchor_id is not None and str(anchor_id) in group["member_ids"] else None
            group["pair_page"] = mirror_pairs.pair_page(case_id, group["group_key"], anchor=anchor)
        elif group["verdict"] is None and anchor_id is not None and str(anchor_id) in group["member_ids"] and (group["facts"].get("neither_named") or group["facts"].get("other_person")):
            group["couple"] = mirror_couple_card.card(case_id, group["group_key"])
    return groups


def _edge_pair_badges(case_id, rows):
    members = {row["flow_id"]: row for row in event_resolution.members(case_id, rows)}
    # Folded records (two-ledger mirrors, same-side payments judged one)
    # count once already; they carry no pending badge.
    folded = {item["flow_id"] for item in db.q_raw(
        "select flow_id from fact_fold_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, [int(key) for key in rows]])} if rows else set()
    observed = {}
    for row in rows.values():
        member = members.get(str(row["id"]), {})
        if member.get("status") == "conflict":
            row["pair_badge"] = "conflict"
        if (row.get("source_ledger") or member.get("status") == "confirmed" or not transaction_time.clock(row)
                or int(row["id"]) in folded):
            continue
        key = tuple(row.get(field) for field in ("payer_account", "payee_account", "currency", "amount"))
        observed.setdefault((*key, transaction_time.basis(row), transaction_time.clock(row)), []).append(row)
    for group in observed.values():
        endpoint = {group[0].get("payer_account"), group[0].get("payee_account")}
        if None not in endpoint and len(endpoint) == 2 and {row.get("self_account") for row in group} >= endpoint:
            for row in group:
                row.setdefault("pair_badge", "pending")


def _aggregate_edge_clues(case_id, account, observations, event_count, role, visible, *, product=False):
    direction = "out" if role == "source" else "in"
    own = {}
    for observation in observations:
        row = (observation if observation.get("self_account") == account
               else ledger_navigation.own_anchor(case_id, account, observation))
        if not row or trace_group_evidence._direction(row, account) != direction:
            return []
        own[row["id"]] = row
    anchors = list(own.values())
    if (len(anchors) != event_count or any(transaction_time.clock(row) is None for row in anchors)
            or len({transaction_time.basis(row) for row in anchors}) != 1
            or len({row["currency"] for row in anchors}) != 1):
        return []
    # Overview clues are limited to original postings strictly before the
    # first selected debit or strictly after the last selected credit.
    before = role == "source"
    boundary = (min if before else max)(anchors, key=transaction_time.clock)
    clock = transaction_time.clock(boundary)
    neighbors = ledger_navigation.neighbors(case_id, account, boundary, role, 50, own_entry=boundary)
    rows = [row for row in neighbors["rows"] if row["id"] in visible and
            (transaction_time.clock(row) < clock if before else transaction_time.clock(row) > clock)]
    return _clues(case_id, account, anchors, rows, role, product=product)


def edge(body, context_reader, *, product=False):
    """Read an unanchored view with amounts from the selected canvas edge IDs."""
    case_id, canvas_id, left, right = body.case_id, body.canvas_id, body.source, body.target
    revision = analysis_snapshot.revision(case_id)
    if revision != body.analysis_revision:
        raise HTTPException(409, "图谱依据已更新，请刷新后核对")
    membership = canvas_membership(case_id, canvas_id)
    if membership != body.membership_digest:
        raise HTTPException(409, "图谱上的关系成员已更新，请刷新后核对")
    forward = _edge_members(case_id, canvas_id, left, right, body.forward_ids)
    reverse = _edge_members(case_id, canvas_id, right, left, body.reverse_ids) if body.reverse_ids else []
    rows = {row["id"]: row for row in (*forward, *reverse)}
    edge_ids = tuple(rows)
    elsewhere = _counted_elsewhere(case_id, canvas_id, rows, body.elsewhere_ids)
    related = db.q("""select * from effective_visible_flows where case_id=?
        and (payer_account in (?,?) or payee_account in (?,?) or self_account in (?,?))
        and id not in (select unnest(?::bigint[]))
        order by trade_time nulls last,id limit ?""",
        [case_id, left, right, left, right, left, right, list(edge_ids), _EDGE_RELATED_LIMIT + 1])
    limited = len(related) > _EDGE_RELATED_LIMIT
    visible = related[:_EDGE_RELATED_LIMIT]
    source_ledger.decorate(case_id, visible)
    rows.update((row["id"], row) for row in visible)
    roles = {}
    destination = _add_recorded_destination(case_id, forward, rows, roles) if product else None
    mirror_groups = _mirror_groups(case_id, rows)
    from .. import same_side_pairs
    same_side_groups = same_side_pairs.groups_for_rows(case_id, [int(key) for key in rows])
    _decorate_rows(case_id, rows, roles)
    _edge_pair_badges(case_id, rows)
    # As the relations are drawn: a payment another relation counts is listed here, never counted again.
    counted = [row for row in forward if row["id"] not in elsewhere]
    front_money = [row for row in counted if not row.get("source_ledger")]
    back_money = [row for row in reverse if not row.get("source_ledger") and row["id"] not in elsewhere]
    directional_funds = _lines(case_id, front_money, back_money)

    reference = None
    suggestions = {"sources": [], "targets": []}
    primary = directional_funds["forward"]
    count = primary["count"]
    if not limited and primary["status"] == "exact" and primary["count"] == {"lower": 1, "upper": 1}:
        seed = counted[0]
        pair = event_resolution.review_pair(case_id, seed)
        if pair["status"] == "confirmed" and {str(row["id"]) for row in counted} <= set(pair["candidate_ids"]):
            reference = {key: seed.get(key) for key in ("trade_time", "amount", "currency")}
            from_case = context_reader(seed["id"], 50, "payer", case_id, for_review=True)
            eligible = set(map(str, rows))
            proposals = read(case_id, canvas_id, seed["id"], 50, from_case, context_reader,
                             overview_reference=True, product=product)
            suggestions = {key: [item for item in items if set(item["ids"]) <= eligible] for key, items in proposals.items()}
    elif (not limited and primary["status"] == "exact" and count["lower"] == count["upper"]
          and 1 < count["lower"] <= 50 and len(counted) <= 100):
        suggestions = {"sources": _aggregate_edge_clues(case_id, left, counted, count["lower"], "source", rows, product=product),
                       "targets": _aggregate_edge_clues(case_id, right, counted, count["lower"], "target", rows, product=product)}

    cards = _cards(rows, left, right)
    token = _issue(case_id, canvas_id, 0, revision, rows, front_money, back_money, membership=membership,
                   trace_cards=suggestions)
    return {"anchor": {**forward[0], "id": None}, "analysis_revision": revision, "rows": _wire_rows(rows),
            "mirror_groups": mirror_groups, "same_side_groups": same_side_groups,
            "ordering": {"status": "partial" if limited else "ok", "reasons": ["edge_context_limit"] if limited else []},
            "suggestions": _public_clues(suggestions), "review": {"token": token, "kind": "edge", "reference": reference, "cards": cards,
                                                   "directional_funds": directional_funds,
                                                   **({"recorded_destination": destination} if destination else {})}}


def _legacy_csv_locator(case_id, flow_id):
    """A source registered before the per-record journal: only its row number is stored."""
    rows = db.q_raw("""select fs.source_row,s.source_id,s.filename,s.mapping_json,session.suffix,session.columns_json
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
            and session.sha256=s.sha256 and session.size_bytes=s.size_bytes
        where fs.case_id=? and fs.flow_id=? and s.row_kind='csv_record' and fs.source_row is not null
          and not exists (select 1 from import_records r where r.case_id=fs.case_id and r.source_id=fs.source_id)
        order by (session.source_state='retained') desc nulls last,(session.suffix is not null) desc,
            (fs.disposition='imported') desc,s.imported_at,
            s.source_id,fs.source_row limit 1""", [case_id, flow_id])
    return rows[0] if rows else None


def _legacy_csv_cells(stream, locator, *, review_headers=False):
    """The registered logical CSV record under its header, or nothing.

    Records are counted as the original parser counted them: csv.reader
    records from 1, the header and empty records included, a quoted multiline
    value being one record. Cells are shown only when one reading of the
    verified bytes reproduces the registered column names exactly, without
    blank or repeated names; otherwise the row number and the original remain.
    """
    with stream:
        try:
            columns = json.loads(locator["columns_json"] or "[]")
            mapping = json.loads(locator["mapping_json"] or "{}")
        except ValueError:
            return []
        # The old reader joined a separate date or time column, registered
        # as _time2, into the transaction time. Its other internal keys name
        # no field.
        roles = [("trade_time" if key == "_time2" else key, column) for key, column in mapping.items()
                 if key == "_time2" or not key.startswith("_")]
        position = locator["source_row"]
        if not columns or len(set(columns)) != len(columns) or not all(columns):
            return []
        for encoding in ("utf-8-sig", "gbk", "gb18030", "utf-8", "utf-16"):
            for separator in (",", "\t", ";", "|", None):
                try:
                    stream.seek(0)
                    text = io.TextIOWrapper(stream, encoding=encoding, newline="")
                    try:
                        if separator is None:
                            sample = text.read(65536)
                            text.seek(0)
                            separator = csv.Sniffer().sniff(sample).delimiter
                        header = None
                        for number, record in enumerate(csv.reader(text, delimiter=separator), 1):
                            if header is None:
                                if number >= position or number > 20:
                                    break
                                if [value.strip() for value in record] == columns:
                                    header = record
                            elif number == position:
                                if len(record) > len(header):
                                    return []
                                if (any(len(value) > 16384 for value in record) or sum(
                                        len(value.encode()) + len(name.encode()) for name, value in zip(columns, record)
                                        ) > import_originals.MAX_PAGE_BYTES):
                                    return []
                                if review_headers and sum(len(v.encode()) + len(h.encode())
                                                          for h, v in zip(header, record)) > import_originals.MAX_PAGE_BYTES:
                                    return []
                                return [{"column": index, "header": header[index - 1] if review_headers else name,
                                         "value": value, "kind": "text",
                                         "fields": list(dict.fromkeys(
                                             field for field, column in roles if column == name))}
                                        for index, (name, value) in enumerate(zip(columns, record), 1)]
                    finally:
                        text.detach()
                except (OSError, ValueError, csv.Error):
                    continue
    return []


def _legacy_csv_open(case_id, flow_id):
    """Called under the DB lock: the registered position and, if intact, the original."""
    locator = _legacy_csv_locator(case_id, flow_id)
    if locator is None:
        return None
    stream = None
    if locator["suffix"]:
        try:
            # Opens a private snapshot only after the stored digest matches.
            stream, _ = imports.get_source_file(case_id, locator["source_id"])
        except ServiceError as error:
            if error.status not in (404, 409):
                raise
    return locator, stream


def _legacy_csv_display(locator):
    # Like the flow source reader: such a source has no member.
    return {"filename": locator["filename"], "member_path": None, "sheet": "", "source_row": locator["source_row"]}


def _finish_original(case_id, canvas_id, anchor_id, flow_id, token, pair, cells, message, *, product):
    """The review must still be current after the original was read outside the lock."""
    with db._lock:
        review = _require(token, case_id, canvas_id, anchor_id=anchor_id)
        if product and cells and flow_id in review.limited_principal_targets:
            finding = "该原行可以回查已记录的往来。先后顺序不足以确定本金归属，本次未核定资金份额。"
            message = f"{message} {finding}" if message else finding
    if window := pair.get("source_observation_window"):
        message = (message + " " if message else "") + window["message"]
    return message


def _original_layout(case_id, locator):
    receipt = db.q_raw("select result_json,request_json from import_sessions where case_id=? and import_id=?",
                       [case_id, locator["source_id"]])
    summary = _review_table_summary(receipt[0]) if receipt else {}
    member = locator["member_path"]
    document = next((item for item in (summary.get("documents") or []) if item["member_path"] == member), {})
    if not document and locator["parser_version"] in feedback_import.SUPPORTED_PROFILES:
        document = {"header_row": 1}
    evidence = [item for item in (summary.get("mapping_evidence") or []) if item.get("member_path") == member]
    return document, evidence


def _original_cells(stream, locator, document, evidence, positions, *, for_layout=False, physical_presence=False,
                    review_headers=False):
    source_roles = [entry for entry in evidence
                    if not (entry.get("field") in ACCOUNT_CARD_FIELDS and entry.get("basis") == "manual_override")]
    try:
        with stream:
            return import_originals.read_cells(stream, locator["suffix"], locator, document, source_roles,
                                               positions, locator["parser_version"], for_layout=for_layout,
                                               physical_presence=physical_presence, review_headers=review_headers)
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
            zipfile.BadZipFile, import_originals.ET.ParseError):
        return {}


def _citation_scope(locator):
    row = locator["header_scope"] or ""
    if not row.isdecimal() or not 0 < int(row) < locator["source_row"]:
        return None
    return {**{key: locator[key] for key in ("source_id", "sha256", "parser_version", "member_path", "source_row")},
            "header_row": int(row)}


def _counterparty_region(locator, evidence):
    # A document can contain both layouts. Classify only the frozen field
    # roles from this posting's physical table area.
    region = [entry for entry in evidence if entry.get("header_row") == locator["header_scope"]]
    fields = {entry["field"]: entry for entry in region}
    if table_import._shape(fields, locator["parser_version"]) != "B":
        return []
    return [entry for entry in region if entry["field"] in {"counter_account", "counter_card"}]


_JOINT_HEADINGS = frozenset(table_import._norm(value) for value in (
    "交易对手账卡号", "交易对方账卡号", "交易对方帐卡号", "对手账卡号", "对方账卡号", "对方帐卡号", "对手帐卡号"))


def _counterparty_heading_kind(entry):
    """"account", "card", "joint" (one column writing either, 账卡号) or None."""
    heading = table_import._norm(entry["column"])
    if entry["basis"] == "verified_region_header" and entry.get("source_role") == "counter_account":
        return "account"
    if entry["basis"] in {"exact_header_alias", "explicit_identity_role", "role_qualified_header"}:
        if heading in table_import._CARD_HEADERS:
            return "card"
        if entry["field"] == "counter_account" and identity_field(heading) == "counter_account":
            return "account"
        if entry["field"] == "counter_account" and heading in _JOINT_HEADINGS:
            return "joint"
    return None


def _cell_kind(heading, value):
    """The kind a counterparty cell states. The column decides; only a joint column (账卡号) is read by the
    written number's shape: a card, else an account, unless the value is unusable (account_keys)."""
    if heading != "joint":
        return heading
    if account_keys.unusable_identifier(value):
        return None
    return "card" if account_keys.identifier_shape(value) == "card" else "account"


def _original_display(locator):
    return {key: locator[key] for key in ("filename", "member_path", "sheet", "source_row")}


def _readable_original(case_id, locators, *, review_headers=False):
    """The first of one flow's registered rows whose retained original still verifies.

    ``locators`` are that flow's rows in ``_locators`` order, so the review
    scope stays the flow and case the caller already admitted. Each original
    is reopened through the full digest check, one at a time, and only after
    the ones before it failed. A verified original whose row cells read wins;
    otherwise the first verified original still offers its file. Returns
    ``(locator, evidence, cells)``, or None when no original verifies.
    """
    verified, failed = None, set()
    for locator in locators:
        source_id, position = locator["source_id"], locator["source_row"]
        if not locator["suffix"] or source_id in failed:
            continue
        with db._lock:
            document, evidence = _original_layout(case_id, locator)
            try:
                stream, _ = imports.get_source_file(case_id, source_id)
            except ServiceError as error:
                if error.status not in (404, 409):
                    raise
                failed.add(source_id)
                continue
        rows = _original_cells(stream, locator, document, evidence, {position}, review_headers=review_headers)
        if cells := rows.get(position, []):
            return locator, evidence, cells
        verified = verified or (locator, evidence, cells)
    return verified


def read_original(case_id, flow_id, position, check):
    """One registered place at a time. No direction, review ticket, decisions or write-back."""
    with db._lock:
        check()
        places = _locators(case_id, [flow_id], include_ledger=True, every_source=True)
        if position > max(1, len(places)):
            raise HTTPException(404, "没有该原行位置")
        if places:
            place = places[position - 1]
            # The booked endpoints are used only to reconstruct a ledger
            # whose flags were reversed. Read that record alone, if needed.
            if not place["ledger_evidence"] and place["direction_basis"] == table_amount_sign.BOOK_BASIS:
                [flow] = db.q("select * from effective_visible_flows_among(?,?)", [case_id, [flow_id]])
                place = _stated_locator(case_id, flow, place)
        else:
            legacy = _legacy_csv_open(case_id, flow_id)
            if not legacy:
                return {"total": 0, "original": None}
    if places:
        # A different readable copy must not masquerade as the requested place.
        read = _readable_original(case_id, [place], review_headers=True)
        original = dict(_original_display(place), cells=read[2] if read else [])
    else:
        place, stream = legacy
        original = dict(_legacy_csv_display(place),
                        cells=_legacy_csv_cells(stream, place, review_headers=True) if stream else [])
    with db._lock:
        check()
    return {"total": len(places) or 1, "original": original}


def _reviewed_record(case_id, canvas_id, anchor_id, flow_id, token):
    review = _require(token, case_id, canvas_id, anchor_id=anchor_id)
    if flow_id not in review.flow_ids:
        raise HTTPException(404, "核对窗口内不存在该流水")
    current = db.q("select * from effective_visible_flows where case_id=? and id=?", [case_id, flow_id])
    if not current:
        raise HTTPException(404, "核对窗口内不存在该流水")
    return review, current[0]


def original(case_id, canvas_id, anchor_id, flow_id, token, *, product=False):
    """The record's original row, with the verification written back to it (F32)."""
    result = _original(case_id, canvas_id, anchor_id, flow_id, token, product=product)
    with db._lock:
        result["verification"] = stored_verification(case_id, flow_id)
    return result


def _original(case_id, canvas_id, anchor_id, flow_id, token, *, product=False):
    with db._lock:
        from . import book_scope
        if books := book_scope.active:
            books.bind_live(case_id, canvas_id, anchor_id)
        review, current = _reviewed_record(case_id, canvas_id, anchor_id, flow_id, token)
        pair = pair_review(case_id, current, product=product)
        visible_ids = [key for key in pair["candidate_ids"] if int(key) in review.flow_ids]
        pair = {**pair, "more": pair["more"] or len(visible_ids) < len(pair["candidate_ids"]),
                "candidate_ids": visible_ids}
        if "voucher_candidate_ids" in pair:
            pair["voucher_candidate_ids"] = [key for key in pair["voucher_candidate_ids"] if int(key) in review.flow_ids]
        if "source_card_clock_gaps" in pair:
            pair["source_card_clock_gaps"] = {key: gap for key, gap in pair["source_card_clock_gaps"].items()
                                             if key in visible_ids}
        if pair.get("ledger_correspondence") and pair["ledger_correspondence"]["peer_id"] not in visible_ids:
            pair.pop("ledger_correspondence")
        if not visible_ids:
            pair.pop("account_pair_lead", None)
        # The place a cell is cited at is the one verify_counterparty_column compares it with.
        locators = [_stated_locator(case_id, current, entry)
                    for entry in _locators(case_id, [flow_id], include_ledger=True, every_source=True)]
        legacy = None if locators else _legacy_csv_open(case_id, flow_id)
        if not locators and legacy is None:
            return {"pair": pair, "originals": [], "message": "这条流水没有已登记的原行位置。"}
        if legacy is not None and legacy[1] is None:
            return {"pair": pair, "originals": [{**_legacy_csv_display(legacy[0]), "cells": [], "download_url": None}],
                    "message": "原行位置仍可核对，原件字节当前不可用。"}
    if legacy is not None:
        # Read outside the lock, like the journalled originals below.
        locator, stream = legacy
        cells = _legacy_csv_cells(stream, locator)
        message = _finish_original(
            case_id, canvas_id, anchor_id, flow_id, token, pair, cells,
            "" if cells else "该来源只登记了原行位置，本次未复原原始单元格，可另存原件核对。", product=product)
        return {"pair": pair, "message": message, "originals": [{
            **_legacy_csv_display(locator), "cells": cells, "citation_scope": None,
            "download_url": None if books else f"/api/v1/cases/{case_id}/sources/{locator['source_id']}/file"}]}
    readable = _readable_original(case_id, locators)
    if readable is None:
        with db._lock:
            _require(token, case_id, canvas_id, anchor_id=anchor_id)
        located = [{**_original_display(locator), "cells": [], "download_url": None} for locator in locators]
        return {"pair": pair, "originals": located,
                "message": "原行位置仍可核对，原件当前不可用。再次添加相同的原件后即可查看，不会重复计入。" if len(located) == 1
                else f"已登记的 {len(located)} 处原行位置仍可核对，各份原件当前均不可用。再次添加相同的原件后即可查看，不会重复计入。"}
    locator, evidence, cells = readable
    display = _original_display(locator)
    download_url = None if books else f"/api/v1/cases/{case_id}/sources/{locator['source_id']}/file"
    message = "" if cells else "本次无法读取原始单元格，可另存原件核对。"
    if cells and (lead := pair.get("account_pair_lead")):
        witnesses = "，".join(f"第 {entry['source_row']} 行可用相邻第 "
                            f"{'、'.join(map(str, entry['balance_witness_rows']))} 行核算"
                            for entry in lead["observations"])
        message = (f"本方账号第 {lead['own_account_column']} 列与对方账卡第 "
                   f"{lead['counterparty_identifier_column']} 列按账号互指。{witnesses}。尚缺能关联两条原行的对应凭据。")
        if location := lead.get("registration_context"):
            for match in location["matches"]:
                message += (f"原第 {match['posting_source_row']} 行的账号与币种可查对开户资料第 {match['source_row']} 行"
                            f"第 {match['account_column']}、{match['currency_column']} 列。")
                if match["card_equals_account"]:
                    message += (f"开户资料第 {match['card_column']} 列卡号和第 {match['account_column']} 列账号同值。"
                                "各来源仍按各自原格读取。")
                if not match["posting_card_present"]:
                    message += "该流水的本方卡号原格为空。"
            if location.get("different_name") and location.get("different_document"):
                message += "查到的两条开户登记姓名和证件号各不相同。"
            message += "开户资料仅供回查登记角色。适用时点、实际控制、该笔交易对应及结算仍待核。"
    if cells and pair["reason"] == _CARD_MIRROR_REASON:
        linked = bool(pair.get("ledger_correspondence", {}).get("origins"))
        message = ("本案两侧原件的卡号互指、原报方向相反且币额相同。本次按一笔账面往来核算，结算效力仍待核。"
                   if linked else "两侧同币同额，本方卡号与对方账卡号的原文双向相符。各自时刻可回查，仍缺可区分的同笔凭据。")
        if window := pair.get("source_card_clock_window_seconds"):
            gaps = pair.get("source_card_clock_gaps", {})
            extra = f"本次按双方本方卡号召回本案活动来源中原报时刻差 {window} 秒以内的候选，两侧原件记载的收付方向相反。"
            if pair["more"]:
                extra += "本次候选范围未查全。"
            if len(gaps) == 1:
                seconds = f"{next(iter(gaps.values())):.6f}".rstrip("0").rstrip(".")
                extra += (f"两侧原报时刻相差 {seconds} 秒。"
                          if linked else f"原报时刻相差 {seconds} 秒，两侧时钟可比性仍需核对。")
            message = f"{message} {extra}"
    if supports := pair.get("ledger_correspondence", {}).get("support_origins"):
        message += " " + "".join(
            f"{entry['filename']} 第 {entry['source_row']} 行第 {entry['column']} 列可回查补报前的原格，"
            f"与第 {entry['same_observation_as']} 行支持同一条账面观察。"
            for entry in supports)
    if gaps := pair.get("source_original_card_gaps"):
        notes = []
        for gap in gaps:
            note = (f"{gap['filename']} 第 {gap['source_row']} 行第 {gap['column']} 列的本方卡号原格为空，"
                    "这条登记线索待核。")
            if gap["linked_card_rows"]:
                linked = "、".join(str(number) for number in gap["linked_card_rows"])
                note += f"同一登记观察可回查该原件第 {linked} 行的本方卡号原格。"
            notes.append(note)
        message += " " + "".join(notes) + "整段排他待核，按原观察分别计量。"
    if competition := pair.get("source_competition"):
        reasons = {"blank_counterparty": "对手原格空白", "placeholder_counterparty": "对手原格为占位",
                   "masked_counterparty": "对手原格有遮蔽", "unproved_counterparty": "对手原格尚不能绑定账方",
                   "other_book_possible": "对手原格可能指向对侧账方", "card_owner_conflict": "本方原卡在另一登记行归属不同账方",
                   "same_book_clock_ambiguous": "同账原报时刻相同，余额顺序待核"}
        locations = [
            f"{item['filename']} 第 {item['source_row']} 行第 {item['column']} 列（{reasons[item['reason']]}）"
            for item in competition["rows"]]
        if locations:
            message += f" 已定位 {competition['count']} 条待排除原记录。"
            message += "原位包括 " + "、".join(locations) + "。"
        if not competition["coverage_complete"]:
            gaps = "、".join(dict.fromkeys(item["filename"] for item in competition["gaps"]))
            message += f" 相关账段尚未核全。待核原件 {gaps}。" if gaps else " 相关账段尚未核全。"
        message += "两条原观察分别计量。"
    region = _counterparty_region(locator, evidence)
    can_verify = bool(cells) and any(_counterparty_heading_kind(entry) for entry in region)
    message = _finish_original(case_id, canvas_id, anchor_id, flow_id, token, pair, cells, message, product=product)
    if passed := locators[:next(index for index, item in enumerate(locators) if item is locator)]:
        places = "、".join(f"{item['filename']} 第 {item['source_row']} 行" for item in passed)
        note = (f"已登记的 {places}当前无法读取原行，本次改用同一流水登记的 "
                f"{locator['filename']} 第 {locator['source_row']} 行。")
        message = (message + " " if message else "") + note
    return {"pair": pair, "originals": [{**display, "cells": cells, "download_url": download_url,
            "citation_scope": _citation_scope(locator) if can_verify else None}], "message": message}


def _counterparty_column_kind(entry, raw_rows, header_row, cell):
    if (entry.get("candidate_count") != "1" or cell["header"] != entry.get("column")
            or cell["kind"] != "text"):
        return None
    kind = _counterparty_heading_kind(entry)
    if entry["basis"] == "verified_region_header":
        parent_row = int(entry["parent_row"])
        parent, leaf = raw_rows.get(parent_row, []), raw_rows.get(header_row, [])
        proof = table_import.table_tiered_headers.inspect(
            parent, leaf, parent_row, lambda value: value["value"] if value["kind"] == "text" else "",
        )
        if not proof or proof["status"] != "verified" or not any(
            index == cell["column"] and role == "counter_account" for index, _, _, role, _ in proof["columns"]
        ):
            return None
    return _cell_kind(kind, table_import._text(cell["value"]))


def _identifier_match(value, identifier):
    """How a counterparty cell of the original reads against the identifier registered from that row.

    "same": the identifier as written, or the same number spelled with
    spaces, hyphens, an apostrophe or a ="..." wrapper split at the same
    places (account_keys, F15); a non-numeric identifier only by its text
    once the wrapper and apostrophe are removed. "other": two identifiers
    written out in full that differ, which the original refutes. "unknown":
    a masked, all-zero or scientific-notation value, one number key split
    at other places, numbers differing only in leading zeros (a display
    format may have written them), or identifiers differing only in letter
    case or in signs that are no letter or digit. Unknown neither supports
    nor refutes."""
    if value == identifier:
        return "same"
    if not (table_import._literal_identity(value) and table_import._literal_identity(identifier)):
        return "unknown"
    left, right = account_keys.spelling_key(value), account_keys.spelling_key(identifier)
    if left is not None and right is not None:
        if left != right:
            return "unknown" if left.isdigit() and right.isdigit() and left.lstrip("0") == right.lstrip("0") else "other"
        places = account_keys._splits(value), account_keys._splits(identifier)
        return "same" if places[0] == places[1] or not all(places) else "unknown"
    plain = account_keys._unwrapped(value), account_keys._unwrapped(identifier)
    if plain[0] == plain[1]:
        return "same"
    bare = ["".join(character for character in text if character.isalnum()).casefold() for text in plain]
    return "unknown" if bare[0] == bare[1] else "other"


def _counterparty_column_verdict(raw_rows, locator, row, region, candidate, citation):
    if not raw_rows:
        return "insufficient", "original_unavailable"
    ledger = json.loads(locator["ledger_evidence"] or "{}")
    direction = ledger.get("direction")
    if not region or ledger.get("kind") != "financial" or direction not in {"in", "out"}:
        return "insufficient", "counterparty_role_unproven"
    counter = "payer_account" if direction == "in" else "payee_account"
    observed = ledger["row"]
    identifier = observed[counter]
    if not identifier or (observed["self_account"], identifier) != (row["raw_self_account"], row["raw_" + counter]):
        return "insufficient", "counterparty_role_unproven"
    cells = {cell["column"]: cell for cell in raw_rows[locator["source_row"]]}
    if not any(int(entry["column_index"]) == citation["column"] for entry in region):
        return "refuted", "counterparty_column_mismatch"
    columns = {}
    for entry in region:
        column = int(entry["column_index"])
        cell = cells.get(column)
        kind = None if cell is None else _counterparty_column_kind(entry, raw_rows, citation["header_row"], cell)
        if not kind or kind in columns:
            return "insufficient", "counterparty_column_not_unique"
        columns[kind] = (column, table_import._text(cell["value"]))
    # In the admitted source row, an explicit account takes precedence. A
    # card can supply the endpoint only when the explicit account is blank.
    # Either filled cell of the row that states the registered identifier
    # supports it; only when every filled cell writes another identifier in
    # full does the original refute the record.
    found = [(kind, column, _identifier_match(value, identifier))
             for kind in ("account", "card") for column, value in [columns.get(kind, (None, ""))] if value]
    same = next(((kind, column) for kind, column, match in found if match == "same"), None)
    if same:
        if (candidate, citation["column"]) != same:
            return "refuted", "counterparty_column_mismatch"
        return "supported", "registered_counterparty_column"
    if found and all(match == "other" for *_, match in found):
        return "refuted", "counterparty_value_mismatch"
    return "insufficient", "counterparty_role_unproven"


def verify_counterparty_column(case_id, canvas_id, anchor_id, flow_id, token, revision, candidate, citation, *, persist=True):
    """Admit a field-only historical receipt against the current locked binding."""
    def outcome(status, reason):
        cited = (db.q("""select m.sha256 from import_members m where m.case_id=? and m.source_id=? and m.member_path=?""",
                      [case_id, citation.get("source_id"), citation.get("member_path")]) if status == "supported" else [])
        record = (citation["sha256"], citation["member_path"], cited[0]["sha256"], citation["source_row"]) if cited else None
        receipt = _verification_receipt(revision, flow_id, status, reason, candidate, citation, anchor_id=anchor_id,
                                        record=record)
        if persist and status == "supported":
            # A check the original supports verifies the record; one it does
            # not leaves the record as it was (F32).
            _store_verification(case_id, receipt)
        return receipt

    with db._lock:
        review, row = _reviewed_record(case_id, canvas_id, anchor_id, flow_id, token)
        if review.revision != revision:
            raise HTTPException(409, "流水来源或关联已更新，请重新打开核对")
        # The citation may name any registered row of this flow, as the record
        # read falls back past an original that no longer verifies; any other
        # place is compared with the preferred row and refuted.
        locators = _locators(case_id, [flow_id], include_ledger=True, every_source=True)
        locator = next((item for item in locators if (item["source_id"], item["member_path"], item["source_row"])
                        == (citation["source_id"], citation["member_path"], citation["source_row"])),
                       locators[0] if locators else None)
        locator = locator and _stated_locator(case_id, row, locator)
        scope = _citation_scope(locator) if locator else None
        if not scope:
            return outcome("insufficient", "counterparty_role_unproven")
        if any(citation[key] != value for key, value in scope.items()):
            return outcome("refuted", "citation_scope_mismatch")
        if locator["disposition"] not in {"imported", "duplicate"} or not locator["suffix"]:
            return outcome("insufficient", "original_unavailable")
        source, member = scope["source_id"], scope["member_path"]
        import_report._scope(case_id, source, member, revision)
        document, evidence = _original_layout(case_id, locator)
        region = _counterparty_region(locator, evidence)
        positions = {locator["source_row"], *(int(entry["parent_row"]) for entry in region if "parent_row" in entry)}
        if len(positions) > 1:
            positions.add(scope["header_row"])
        session = imports._source_session(case_id, source)

    # The reopened bytes must match the registered SHA; decode that independent
    # snapshot outside the case writer lock.
    try:
        stream = imports._source(session, snapshot=True)
    except ServiceError as error:
        if error.status != 409:
            raise
        status, reason = "insufficient", "original_unavailable"
    else:
        raw_rows = _original_cells(stream, locator, document, evidence, positions)
        status, reason = _counterparty_column_verdict(raw_rows, locator, row, region, candidate, citation)
    with db._lock:
        _require(token, case_id, canvas_id, anchor_id=anchor_id)
        _, registered, _, _ = import_report._scope(case_id, source, member, revision)
        if (registered["sha256"], registered["parser_version"]) != (scope["sha256"], scope["parser_version"]):
            raise HTTPException(409, "原件依据已更新，请重新打开核对")
        if not imports.source_is_available(case_id, source):
            return outcome("insufficient", "original_unavailable")
        return outcome(status, reason)


# The verdict a receipt records; a carried receipt of another verifier is not trusted.
VERIFIER = "counterparty-identifier-column-v1"
# Rows read from one original member at a time; a failed read is split down to single rows.
_READ_CHUNK = 64


def _verification_receipt(revision, flow_id, status, reason, candidate=None, citation=None, *, automatic=False,
                          anchor_id=None, record=None):
    """A rule-control receipt; an original that supports the cited column verifies it (F32).

    ``record`` is the identity of the record's original row the receipt rests
    on (source digest, member path and digest, physical row): the receipt
    holds while the record keeps that row, whatever else is written later."""
    return {"proposition": "counterparty_identifier_column", "classification": "rule_control",
            "analysis_revision": revision, "business_status": "verified" if status == "supported" else "pending",
            "evidence_status": status, "reason": reason, "flow_id": str(flow_id), "candidate": candidate,
            "citation": citation, "verifier": VERIFIER, "record": list(record) if record else None,
            "anchor_id": str(anchor_id) if anchor_id else None, **({"verified_by": "automatic"} if automatic else {})}


def flow_identities(case_id, flow_ids, *, every=False):
    """Each record's original-row identity: (source digest, member path, member digest, physical row).

    One row per record, chosen by content (an imported row first), never by
    source IDs, so a restored case names the same row. ``every``: all of them, as a list."""
    ids = sorted({int(flow_id) for flow_id in flow_ids})
    if not ids:
        return {}
    found = {}
    for row in db.q("""select fs.flow_id,s.sha256,r.member_path,m.sha256 member_sha256,r.source_row
                from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
                join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
                order by fs.flow_id,(r.disposition='imported') desc,s.sha256,r.member_path,r.source_row""", [case_id, ids]):
        found.setdefault(row["flow_id"], []).append(
            (row["sha256"], row["member_path"], row["member_sha256"], int(row["source_row"])))
    return found if every else {flow: identities[0] for flow, identities in found.items()}


def holds_identity(case_id, flow_id, identity):
    """Whether the record still has that original row."""
    sha, member_path, member_sha, source_row = identity
    return bool(db.q("""select 1 from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where fs.case_id=? and fs.flow_id=? and s.sha256=? and r.member_path=? and m.sha256=? and r.source_row=?
          and r.disposition<>'removed' limit 1""", [case_id, int(flow_id), sha, member_path, member_sha, int(source_row)]))


def _store_verification(case_id, *receipts):
    if receipts:
        db.x("""insert into trace_verifications(case_id,flow_id,analysis_revision,receipt_json)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])
                on conflict(case_id,flow_id) do update set analysis_revision=excluded.analysis_revision,
                  receipt_json=excluded.receipt_json,recorded_at=excluded.recorded_at""",
             [case_id, [int(receipt["flow_id"]) for receipt in receipts],
              [receipt["analysis_revision"] for receipt in receipts],
              [json.dumps(receipt, ensure_ascii=False) for receipt in receipts]])


def carry_verifications(case_id, receipts):
    """``receipts`` [(record, anchor or None, receipt)] of records that a new reading of their original replaced by these:
    each stands where its record has the original row it read, unless that was checked again meanwhile."""
    ids = sorted({flow_id for flow_id, _, _ in receipts})
    if not ids:
        return
    sources = {}
    for row in db.q("""select fs.flow_id,fs.source_id,s.sha256,r.member_path,m.sha256 member_sha256,r.source_row
            from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
              and fs.flow_id not in (select flow_id from trace_verifications where case_id=?)
            order by fs.source_id""", [case_id, ids, case_id]):
        sources.setdefault((row["flow_id"], row["sha256"], row["member_path"], row["member_sha256"], int(row["source_row"])),
                           row["source_id"])
    revision, carried = analysis_snapshot.revision(case_id), {}
    # Of two records that are one now, a check that proved something goes before one that is open.
    for flow_id, anchor_id, receipt in sorted(receipts, key=lambda item: item[2].get("business_status") != "verified"):
        citation = receipt.get("citation")
        if flow_id not in carried and (source_id := sources.get((flow_id, *(receipt.get("record") or ())))):
            carried[flow_id] = {**receipt, "analysis_revision": revision, "flow_id": str(flow_id),
                                "anchor_id": str(anchor_id) if anchor_id else None,
                                "citation": {**citation, "source_id": source_id} if citation else None}
    _store_verification(case_id, *carried.values())


def _stored(case_id, flow_ids):
    """The written-back receipts that still hold: by their original row, else by the current revision."""
    ids = sorted({int(flow_id) for flow_id in flow_ids})
    if not ids:
        return {}
    revision = analysis_snapshot.revision(case_id)
    found = {}
    for row in db.q("""select flow_id,analysis_revision,receipt_json from trace_verifications
            where case_id=? and flow_id in (select unnest(?::bigint[])) order by flow_id""", [case_id, ids]):
        receipt = json.loads(row["receipt_json"])
        record = receipt.get("record")
        if record and holds_identity(case_id, row["flow_id"], record) or not record and row["analysis_revision"] == revision:
            found[int(row["flow_id"])] = receipt
    return found


def stored_verification(case_id, flow_id):
    """The verification written back for a record, while the record it rests on is unchanged; else None."""
    return _stored(case_id, [flow_id]).get(int(flow_id))


def auto_verify(case_id, flow_ids, anchors=None):
    """Check destinations' counterparties against their original rows before adoption (F32).

    The cited column is the one each original row fills for the counterparty
    (its account, else its card; for a two-ended table, the end that is not
    the account the anchor and the record share), read by the same verdict as
    the manual check. The records are read in one query and each original
    member in row chunks within the page budget, a failed chunk again row by
    row; a row that cannot be read is a read failure (``original_unreadable``).
    An earlier verified result is never downgraded by a later automatic one.
    The receipts are written back and returned by flow ID, each naming the
    anchor it was adopted for (``anchors``); the caller holds the case transaction."""
    anchors = anchors or {}
    revision = analysis_snapshot.revision(case_id)
    ids = sorted({int(flow_id) for flow_id in flow_ids})
    if not ids:
        return {}
    rows = {row["id"]: row for row in db.q(
        "select * from effective_visible_flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case_id, sorted({*ids, *map(int, anchors.values())})])}
    # A step is read from the own ledger's record of its anchor, which writes the account as the destination does.
    read_from = {key: int(anchor) for key, anchor in anchors.items()}
    steps = {key: (anchor, rows[key]["self_account"]) for key, anchor in read_from.items()
             if anchor in rows and key in rows and rows[key]["self_account"]}
    with ledger_navigation.one_reading():
        own = {step: int(ledger_navigation.own_record(case_id, step[1], rows[step[0]])[0]["id"]) for step in set(steps.values())}
    read_from.update((key, own[step]) for key, step in steps.items())
    if unread := sorted(set(read_from.values()) - rows.keys()):
        rows.update((row["id"], row) for row in db.q(
            "select * from effective_visible_flows_among(?,?)", [case_id, unread]))
    locators = {}
    for item in _locators(case_id, ids, include_ledger=True, every_source=True):
        if item["flow_id"] not in locators and item["disposition"] in {"imported", "duplicate"} and item["suffix"]:
            locators[item["flow_id"]] = item
    identities = flow_identities(case_id, ids)
    receipts, members = {}, defaultdict(list)
    for flow_id in ids:
        if flow_id in rows and flow_id in locators:
            locator = locators[flow_id]
            members[(locator["source_id"], locator["member_path"])].append(flow_id)
        else:
            receipts[flow_id] = _verification_receipt(revision, flow_id, "insufficient", "original_unavailable", automatic=True,
                                                      anchor_id=anchors.get(flow_id), record=identities.get(flow_id))
    for (source_id, _member), member_ids in members.items():
        shared = {key: _shared_account(rows.get(key), rows.get(read_from.get(key))) for key in member_ids}
        receipts.update(_member_verdicts(case_id, source_id, [(rows[key], locators[key]) for key in member_ids],
                                         revision, anchors, shared))
    earlier = _stored(case_id, ids)
    for flow_id, old in earlier.items():
        if old.get("business_status") == "verified" and receipts[flow_id].get("business_status") != "verified":
            receipts[flow_id] = old
    _store_verification(case_id, *(receipt for flow_id, receipt in receipts.items() if receipt is not earlier.get(flow_id)))
    return receipts


def _shared_account(row, anchor):
    """The account a step's record and its anchor share: the record's own side, not its counterparty."""
    if not row or not anchor:
        return None
    shared = {row.get("raw_payer_account"), row.get("raw_payee_account")} & {
        anchor.get("raw_payer_account"), anchor.get("raw_payee_account")} - {None, ""}
    if len(shared) == 2:
        # Opposite transfers may share both endpoints. Only an explicit
        # common book holder disambiguates whose statement is under review.
        own = row.get("raw_self_account")
        if (own in shared and own == anchor.get("raw_self_account")
                and row.get("raw_payer_account") == anchor.get("raw_payee_account")
                and row.get("raw_payee_account") == anchor.get("raw_payer_account")):
            return own
    return next(iter(shared)) if len(shared) == 1 else None


def _read_rows(case_id, source_id, locator, document, evidence, positions, extra, *, physical_presence=False):
    """Cells of the wanted rows, chunked within the page budget; positions no read could deliver are returned apart."""
    source_roles = [entry for entry in evidence
                    if not (entry.get("field") in ACCOUNT_CARD_FIELDS and entry.get("basis") == "manual_override")]
    session = imports._source_session(case_id, source_id)
    cells, failed = {}, set()
    queue = [sorted(positions)[start:start + _READ_CHUNK] for start in range(0, len(positions), _READ_CHUNK)]
    while queue:
        chunk = queue.pop()
        try:
            with imports._source(session, snapshot=True) as stream:
                cells.update(import_originals.read_cells(stream, locator["suffix"], locator, document, source_roles,
                                                         {*chunk, *extra}, locator["parser_version"],
                                                         physical_presence=physical_presence))
        except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
                zipfile.BadZipFile, import_originals.ET.ParseError):
            if len(chunk) == 1:
                failed.update(chunk)
            else:
                queue += [chunk[:len(chunk) // 2], chunk[len(chunk) // 2:]]
    return cells, failed


def _physical_header(locator, document):
    """Two-ended rows may have no own-ledger scope. Use the registered header covering this row."""
    row = locator["source_row"]
    headers = (document.get("header_row"), *document.get("header_rows", ()))
    header = max((n for n in headers if type(n) is int and 0 < n <= row), default=None)
    if header and header < row and locator["header_scope"] in (None, str(header)):
        return str(header)


def _turned_locator(row, locator, document):
    """The locator of a posting in a ledger whose flags all say the opposite of its balances
    (``table_amount_sign.BOOK_BASIS``). Its import keeps no snapshot, since the flag as written states another way
    than the one booked. What was booked stands in for it here, and proves nothing until it is held against the cells
    (`_counterparty_column_verdict`, `trace_route._turned_posting`)."""
    header = _physical_header(locator, document)
    ends = [row["self_account"] == row[side + "_account"] for side in ("payee", "payer")]
    if not header or not row["raw_self_account"] or ends[0] == ends[1]:
        return locator
    booked = {**{key: row[key] and transaction_time.text(row[key]) for key in ("trade_time", "trade_time_utc")},
              "amount": str(row["amount"]), "balance": None if row["balance"] is None else str(row["balance"]), "currency": row["currency"],
              **{name: row["raw_" + name] or "" for name in ("self_account", "payer_account", "payee_account")}}
    return {**locator, "header_scope": header, "turned": True, "ledger_evidence": json.dumps({
        "kind": "financial", "header_scope": int(header), "direction": "in" if ends[0] else "out", "row": booked,
        "reported_status": locator["reported_status"] or "unknown"}, ensure_ascii=False)}


def _stated_locator(case_id, row, locator):
    """The locator as its import kept it, or as booked in a ledger whose flags are turned (``_turned_locator``)."""
    if locator["ledger_evidence"] or locator["direction_basis"] != table_amount_sign.BOOK_BASIS:
        return locator
    return _turned_locator(row, locator, _original_layout(case_id, locator)[0])


def _two_ended_region(locator, evidence, *, document=None):
    """For a table with a payer and a payee on every row: the header row and each end's account column."""
    header = _physical_header(locator, document) if document is not None else locator["header_scope"]
    if not header or not header.isdecimal() or not 0 < int(header) < locator["source_row"]:
        return None
    columns = {}
    for entry in evidence:
        field = entry.get("field")
        if entry.get("header_row") != header or field not in {"payer_account", "payee_account"}:
            continue
        if field in columns or entry.get("candidate_count") != "1" or entry.get("basis") == "manual_override":
            return None
        columns[field] = int(entry["column_index"])
    if len(set(columns.values())) == 2:
        return int(header), columns


def _member_verdicts(case_id, source_id, entries, revision, anchors, shared, *, original_cells=None):
    """The automatic verdicts of one original member's rows, from chunked reads of its cells."""
    def receipt(row, locator, status, reason, candidate=None, citation=None):
        identity = (locator["sha256"], locator["member_path"], locator["member_sha256"], int(locator["source_row"]))
        return row["id"], _verification_receipt(revision, row["id"], status, reason, candidate, citation, automatic=True,
                                                anchor_id=anchors.get(int(row["id"])), record=identity)
    document, evidence = _original_layout(case_id, entries[0][1])
    entries = [(row, _turned_locator(row, locator, document)
                if not locator["ledger_evidence"] and locator.get("direction_basis") == table_amount_sign.BOOK_BASIS else locator)
               for row, locator in entries]
    plans, positions, extra = {}, set(), set()
    result = {}
    for row, locator in entries:
        if scope := _citation_scope(locator):
            region = _counterparty_region(locator, evidence)
            if region:
                plans[row["id"]] = ("ledger", region, scope)
                positions.add(locator["source_row"])
                parents = {int(entry["parent_row"]) for entry in region if "parent_row" in entry}
                if parents:
                    extra |= parents | {scope["header_row"]}
                continue
        if shared.get(row["id"]) and (two := _two_ended_region(locator, evidence, document=document)):
            plans[row["id"]] = ("two_ended", two, None)
            positions.add(locator["source_row"])
            continue
        result.update([receipt(row, locator, "insufficient", "counterparty_role_unproven")])
    if not plans:
        if original_cells is None or not all(_citation_scope(locator) for _, locator in entries):
            return result
        # A statement can report the book movements without naming either
        # peer. Return the physical cells for share checks only. No column
        # verdict is upgraded by this read.
        positions.update(locator["source_row"] for _, locator in entries)
    try:
        if original_cells is not None:
            extra.update(int(locator["header_scope"]) for _, locator in entries)
        cells, failed = _read_rows(case_id, source_id, entries[0][1], document, evidence, positions, extra,
                                   physical_presence=original_cells is not None)
    except ServiceError as error:
        if error.status != 409:
            raise
        return {**result, **dict(receipt(row, locator, "insufficient", "original_unavailable")
                                 for row, locator in entries if row["id"] in plans)}
    if original_cells is not None:
        original_cells.update(cells)
    for row, locator in entries:
        if row["id"] not in plans:
            continue
        if locator["source_row"] in failed or locator["source_row"] not in cells:
            result.update([receipt(row, locator, "insufficient", "original_unreadable")])
            continue
        kind, region, scope = plans[row["id"]]
        line = {cell["column"]: cell for cell in cells[locator["source_row"]]}
        if kind == "two_ended":
            header_row, columns = region
            side = "payee" if row.get("raw_payer_account") == shared[row["id"]] else "payer"
            column = columns[side + "_account"]
            citation = {**{key: locator[key] for key in ("source_id", "sha256", "parser_version", "member_path", "source_row")},
                        "header_row": header_row, "column": column}
            value = table_import._text(line[column]["value"]) if column in line else ""
            match = _identifier_match(value, row.get("raw_" + side + "_account") or "") if value else None
            if match == "same":
                result.update([receipt(row, locator, "supported", "registered_counterparty_column", "account", citation)])
            elif match == "other":
                result.update([receipt(row, locator, "refuted", "counterparty_value_mismatch", "account", citation)])
            else:
                result.update([receipt(row, locator, "insufficient", "counterparty_role_unproven")])
            continue
        filled = {}
        for entry in region:
            column = int(entry["column_index"])
            heading = _counterparty_heading_kind(entry)
            text = table_import._text(line[column]["value"]) if column in line else ""
            heading = _cell_kind(heading, text) if text else None
            if heading and heading not in filled:
                filled[heading] = column
        candidate = next((heading for heading in ("account", "card") if heading in filled), None)
        if candidate is None:
            result.update([receipt(row, locator, "insufficient", "counterparty_role_unproven")])
            continue
        citation = {**scope, "column": filled[candidate]}
        status, reason = _counterparty_column_verdict(cells, locator, row, region, candidate, citation)
        result.update([receipt(row, locator, status, reason, candidate, citation)])
    return result


def carried_verifications(case_id, flow_ids, anchors=None):
    """The receipts of records whose originals this case does not hold (a restored package).

    Nothing is read again: a receipt the package carried and the restore
    trusted stays; a record without one reads pending, ``original_unavailable``.
    Returned by flow ID; the caller holds the case transaction."""
    anchors = anchors or {}
    revision = analysis_snapshot.revision(case_id)
    ids = sorted({int(flow_id) for flow_id in flow_ids})
    receipts = _stored(case_id, ids)
    identities = flow_identities(case_id, ids)
    missing = [_verification_receipt(revision, flow_id, "insufficient", "original_unavailable", automatic=True,
                                     anchor_id=anchors.get(flow_id), record=identities.get(flow_id))
               for flow_id in ids if flow_id not in receipts]
    _store_verification(case_id, *missing)
    return {**receipts, **{int(receipt["flow_id"]): receipt for receipt in missing}}


# ---------------- verification evidence in a case package (format 10) ----------------

def packaged_verifications(case_id):
    """The receipts a package carries, each bound to the original row it rests on.

    A package is not signed: a carried receipt states that the record was so
    verified before export, as recorded in the package. Only receipts that
    still hold and name their original row travel."""
    rows = db.q("select flow_id,receipt_json from trace_verifications where case_id=? order by flow_id", [case_id])
    held = _stored(case_id, [row["flow_id"] for row in rows])
    flows = {row["id"] for row in db.q("select id from flows where case_id=?", [case_id])}
    carried = []
    for flow_id, receipt in sorted(held.items()):
        record = receipt.get("record")
        anchor = int(receipt["anchor_id"]) if receipt.get("anchor_id") else 0
        if not record or receipt.get("verifier") != VERIFIER:
            continue
        if anchor and anchor not in flows:
            # The anchor that led to the check was withdrawn; the check rests on
            # the record's own original row and travels without it (L3).
            anchor, receipt = 0, {**receipt, "anchor_id": None}
        carried.append({"flow_id": flow_id, "anchor_id": anchor, "verifier": VERIFIER,
                        "source_sha256": record[0], "member_path": record[1], "member_sha256": record[2],
                        "source_row": int(record[3]), "receipt_json": json.dumps(receipt, ensure_ascii=False)})
    return carried


def restore_verifications(con, case_id, path, flow_mapping):
    """Admit carried receipts whose original rows the restored case holds with the same identity.

    A receipt is bound to its record's original row (source digest, member
    path and digest, physical row), to its record and anchor flows and to its
    verifier. One that does not match is not trusted: the record reads pending,
    ``original_unavailable``, with a diagnostic; it never fails the restore."""
    from .. import diagnostics
    revision = analysis_snapshot.revision(case_id)
    rows = con.execute(f"""select p.flow_id,f.new_id,p.anchor_id,a.new_id,p.verifier,p.source_sha256,p.member_path,
            p.member_sha256,p.source_row,p.receipt_json
        from read_parquet(?) p left join {flow_mapping} f on f.old_id=p.flow_id
        left join {flow_mapping} a on a.old_id=p.anchor_id order by p.flow_id""", [str(path)]).fetchall()
    trusted, untrusted = [], []
    for old_flow, flow_id, old_anchor, anchor_id, verifier, source_sha256, member_path, member_sha256, source_row, text in rows:
        if flow_id is None:
            continue
        identity = (source_sha256, member_path, member_sha256, source_row)
        try:
            receipt = json.loads(text)
            citation = receipt.get("citation")
            consistent = (isinstance(receipt, dict) and verifier == VERIFIER == receipt.get("verifier")
                          and receipt.get("flow_id") == str(old_flow) and receipt.get("record") == list(identity)
                          and receipt.get("business_status") == ("verified" if receipt.get("evidence_status") == "supported" else "pending")
                          and (citation is None or (citation.get("sha256"), citation.get("member_path"), citation.get("source_row"))
                               == (source_sha256, member_path, source_row))
                          and (receipt.get("anchor_id") or None) == (str(old_anchor) if old_anchor else None)
                          and (not old_anchor or anchor_id is not None))
        except (TypeError, ValueError, KeyError, AttributeError):
            consistent = False
        held = consistent and con.execute("""select fs.source_id from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where fs.case_id=? and fs.flow_id=? and s.sha256=? and r.member_path=? and r.source_row=? and m.sha256=?
            order by fs.source_id limit 1""", [case_id, flow_id, source_sha256, member_path, source_row, member_sha256]).fetchone()
        if held:
            trusted.append({**receipt, "analysis_revision": revision, "flow_id": str(flow_id),
                            "anchor_id": str(anchor_id) if old_anchor else None,
                            "citation": {**citation, "source_id": held[0]} if citation else None,
                            "restored_from_package": True})
        else:
            diagnostics.record("package_verification_untrusted", flow_id=int(old_flow))
            untrusted.append(_verification_receipt(revision, flow_id, "insufficient", "original_unavailable",
                                                   automatic=True, anchor_id=anchor_id))
    _store_verification(case_id, *trusted, *untrusted)
