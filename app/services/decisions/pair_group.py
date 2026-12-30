"""A pending two-ledger card asks for the anchor's other original posting.

The model may nominate one row. The verifier must still account for every
posting in both ledgers, without assuming the suggested matching is right.
"""
from decimal import Decimal
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from ... import (account_keys, balance_chain, counterparty, db, feedback_import, mirror_pairs, source_ledger,
                 table_import, time_precision, transaction_time)
from .. import trace_review
from . import calibration, card_queue, claims, evidence_pair, investigate, pair_assessed, pending_clock, procedures, registry
from .evidence import Unavailable

POLICY = "mirror-group-correspondence-v5"
_MISSING = "pair_original_unavailable"
registry.register_reasons({_MISSING}, kind="improvable")
# Neither row writes a counterparty account, a name or a number: they met by time and amount alone (mirror_pairs._meetings),
# which the check (pair_assessed) never accepts. No model is asked to guess it; the user decides.
_SILENT = "pair_nothing_written"
registry.register_reasons({_SILENT}, kind="undecidable")
# The user took an answer about this pair back: it is theirs to decide.
_REOPENED = "pair_reopened"
registry.register_reasons({_REOPENED}, kind="undecidable")
# Whether a model's answer may be adopted here. One payment and one receipt have a check of their own
# (pair_assessed); larger groups only the rules' own closure, which a pending group fails. Shut until the
# check has a calibrated unit: no question is asked meanwhile.
MODEL_PATH = False


_NATIVE_LAYOUTS = (frozenset(feedback_import.COLUMNS), table_import.BANK_FEEDBACK_31_COLUMNS)
_NATIVE_ROLES = {
    "交易流水号": ("trade_no", "source_transaction_id"),
    "传票号": ("trade_no", "source_slip_reference"),
    "日志号": ("trade_no", "source_log_reference"),
    "凭证号": ("trade_no", "independent_voucher_reference"),
    "凭证种类": ("voucher_type", "independent_voucher_type"),
    "摘要说明": ("summary", "summary"),
    "备注": ("remark", "remark"),
}


def _native_text_matches(row, locator, cells, raw):
    """Require a one-to-one match of the frozen roles, physical columns and original text."""
    try:
        excerpts = json.loads(locator.get("field_evidence") or "[]")
    except (TypeError, ValueError):
        return False
    if not isinstance(excerpts, list) or len(raw) != len(cells):
        return False
    by_column = {}
    for entry in excerpts:
        column = entry.get("column_index") if isinstance(entry, dict) else None
        if type(column) is not int or not 1 <= column <= len(raw) or column in by_column:
            return False
        by_column[column] = entry
    values = {}
    for number, (cell, (column, heading, value)) in enumerate(zip(cells, raw), 1):
        name = heading.strip()
        entry = by_column.get(number, {})
        if entry and (entry.get("column") not in (name, heading) or entry.get("raw") != value):
            return False
        if name not in _NATIVE_ROLES:
            if (any(field in ("trade_no", "voucher_reference", "voucher_type", "summary", "remark")
                    for field in [*cell["fields"], entry.get("field")])
                    or any(entry.get("role") == role for _, role in _NATIVE_ROLES.values())):
                return False
            continue
        field, role = _NATIVE_ROLES[name]
        # The layout distinguishes the voucher, while the row receipt groups all numbers under trade_no.
        mapped = "voucher_reference" if role == "independent_voucher_reference" else field
        if (type(column) is not int or column != number or type(cell.get("column")) is not int or cell["column"] != number
                or str(cell.get("header_row")) != locator["header_scope"] or cell.get("header") not in (name, heading)
                or cell["fields"] != [mapped] or cell.get("present") is not True
                or not isinstance(value, str) or cell.get("value") != value
                or (entry.get("field"), entry.get("role")) != (field, role)):
            return False
        values[name] = value
    return (values["交易流水号"].strip() == row["trade_no"]
            and values["摘要说明"] == (row["summary"] or ""))


def _posting(row, paying, original):
    """A recorded financial row with explicit own and opposite account columns."""
    locator, cells, raw = original
    ledger = json.loads(locator["ledger_evidence"] or "{}")
    saved = ledger.get("row") or {}
    own, other = ("payer_account", "payee_account") if paying else ("payee_account", "payer_account")
    if (ledger.get("kind") != "financial" or ledger.get("issues")
            or ledger.get("reported_status") not in {"source_reported_success", "unknown"}
            or ledger.get("direction") != ("out" if paying else "in")
            or source_ledger.currency_of(ledger) != row["currency"]
            or not time_precision.writes_seconds(locator, stamp=row["trade_time"])
            or saved.get("self_account") != row["self_account"] or row["self_account"] != row[own]
            or any(not row[key] or counterparty.is_placeholder(row[key]) or account_keys.partial_number(row[key])
                   or saved.get(key) != row[key] or row[key] != row["raw_" + key] for key in (own, other))
            or any(transaction_time.parsed(saved.get(key)) != row[key] for key in ("trade_time", "trade_time_utc"))
            or any(saved.get(key) is None or Decimal(saved[key]) != row[key] for key in ("amount", "balance"))
            or any((saved.get(key) or "") != (row[key] or "") for key in ("summary", "trade_no"))):
        return False
    fields = {}
    for cell in cells:
        for role in cell["fields"]:
            fields.setdefault(role, []).append(cell)
    if not all(len(fields.get(role, ())) == 1 and fields[role][0]["present"] for role in (
            "self_account", "counter_account", "direction", "trade_time", "amount", "currency", "balance")):
        return False
    headings = frozenset(header.strip() for _, header, _ in raw if isinstance(header, str))
    # A competing row need not carry a serial. Only a claimed serial needs role disambiguation.
    if (row["trade_no"] and locator.get("parser_version") in table_import.NATIVE_OBSERVATION_PROFILES
            and len(raw) == len(headings) and headings in _NATIVE_LAYOUTS):
        if not _native_text_matches(row, locator, cells, raw):
            return False
    else:
        # Ordinary summaries can join several ordered, de-duplicated original cells.
        summaries = fields.get("summary", ())
        if row["summary"]:
            if not summaries or any(not cell["present"] or not isinstance(cell["value"], str) for cell in summaries):
                return False
            texts = (cell["value"].strip() for cell in summaries)
            if "；".join(dict.fromkeys(text for text in texts if text)) != row["summary"]:
                return False
        if row["trade_no"] and not (len(fields.get("trade_no", ())) == 1 and fields["trade_no"][0]["present"]
                                    and fields["trade_no"][0]["value"].strip() == row["trade_no"]):
            return False
    direction, basis = trace_review._review_book_direction(
        row, json.loads(locator["identity_evidence"] or "{}"), locator, fields["direction"][0]["value"], ())
    return (direction == ledger["direction"] and basis == "source_marker"
            and fields["self_account"][0]["value"].strip() == row[own]
            and fields["counter_account"][0]["value"].strip() == row[other]
            and balance_chain.eligible_heading(fields["balance"][0]["header"]))


def _reciprocal(payer, payee):
    """Two different local serials explicitly qualified as this payment's.

    This can explain why the coded summaries differ. It does not remove
    any edge from the clock graph or prove correspondence on its own.
    """
    def names(row, role, other):
        value = mirror_pairs._plain_serial(other)
        text = (row["summary"] or "").strip()
        if (not value or not any(char.isdigit() for char in value) or len(value) < 6
                or re.search("[xX]{3,}|[*＊]", value) or not text.startswith(("本次", "本笔"))):
            return False
        match = mirror_pairs._NAMED_SERIAL.fullmatch(mirror_pairs._fold_text(text[2:].strip()))
        return match and match[1] == role and match[2] == mirror_pairs._fold_text(value) and text.endswith(value)

    return (payer["trade_no"] != payee["trade_no"] and names(payer, "收款", payee) and names(payee, "付款", payer))


def _proof(case_id, group, pair, originals):
    """Under W3 and W5 a closed pair of books must admit a full matching.

    Removing a proposed edge must make a full matching impossible. Use all
    time-compatible edges, never a model ranking, an ID order or a number
    to prune competition. Contradictions may only veto the result.
    """
    ids = set(group.rows)
    if (group.unpaired or group.apart or len(group.payers) != len(group.payees)
            or group.dated or group.dated.minute
            or len({mirror_pairs._rule_key(row) for row in group.rows.values()}) != 1
            or not all(_posting(row, key in group.payer_ids, originals[key]) for key, row in group.rows.items())
            or any(ids.intersection(marked) for marked in mirror_pairs._reversals(case_id))):
        return None
    if db.q_raw("""select 1 from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))
                   and status in ('confirmed','conflict')
        union all select 1 from same_side_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))
        limit 1""", [case_id, list(ids), case_id, list(ids)]):
        return None
    graph = {p["id"]: {q["id"] for q in group.payees if mirror_pairs._may_meet(p, q, group.dated)}
             for p in group.payers}
    matched = mirror_pairs._kuhn(graph, graph)
    if len(matched) != len(graph) or matched.get(pair[0]) != pair[1]:
        return None
    # Later contradiction checks use that whole assignment. Do not let an
    # arbitrary maximum matching decide which other postings are compared.
    for payer, payee in matched.items():
        without = {**graph, payer: graph[payer] - {payee}}
        if len(mirror_pairs._kuhn(graph, without)) == len(graph):
            return None

    # The program must not turn the chosen posting into a way to dispose
    # of a rival with a conflicting original or an opposite posting order.
    serials = [n for row in group.rows.values() if (n := mirror_pairs._plain_serial(row))]
    if len(serials) != len(set(serials)):
        return None
    assignment = [(group.rows[a], group.rows[b]) for a, b in matched.items()]
    if mirror_pairs._crossing([(mirror_pairs._reach(a, group.dated), mirror_pairs._reach(b, group.dated))
                               for a, b in assignment]):
        return None
    for a, b in assignment:
        found = group.find(a["id"], b["id"])
        if (not found or found["reference_conflict"] or found["order_conflict"]
                or not (_reciprocal(a, b) or len(ids) > 2 and mirror_pairs._silent(a, b))
                or any(mirror_pairs._shares(group.references, row["id"], other["id"])
                       or not mirror_pairs._numberless(other["trade_no"]) and other["trade_no"] in (row["summary"] or "")
                       for row, rivals in ((a, group.payees), (b, group.payers))
                       for other in rivals if other["id"] not in (a["id"], b["id"]))):
            return None

    # Include both outside bookends and any rows the displayed group omitted.
    # The original bytes of every contributing member must have verified.
    first = group.payers[0]
    low, high = mirror_pairs.proof_window((mirror_pairs._reach(row, group.dated), False) for row in group.rows.values())
    spans, witnesses, days = [], set(), set()
    for side in (group.payers, group.payees):
        offsets = {row["trade_time"] - mirror_pairs._clock(row) for row in side}
        if len(offsets) != 1:
            return None
        offset = offsets.pop()
        span = (side[0]["self_account"], first["currency"],
                mirror_pairs._clamped(low, offset), mirror_pairs._clamped(high, offset))
        spans.append(span)
        books = balance_chain._span_rows(case_id, *span)
        if not books or any(key not in ids and all(row[k] == first[k] for k in ("payer_account", "payee_account", "amount"))
                            for key, row in books.items() if span[2] <= row["trade_time"] <= span[3]):
            return None
        witnesses.update(books)
        days.update(row["trade_time"].date() for row in books.values())
    sources = evidence_pair._sources(case_id, sorted(witnesses))
    verified = {(item["source_id"], item["member_path"]) for item, _, _ in originals.values()}
    if (not ids <= witnesses or witnesses != sources.keys()
            or any((s, m) not in verified for s, _, m in sources.values())
            or not all(balance_chain.closed_by_time(case_id, spans))):
        return None
    # A gap may be a rival anywhere in the pending group, or break a
    # balance link at either bookend. Keep two days around those links for
    # unknown offsets and day precision. Never mix in a zoned ledger.
    start = end = None
    if first["trade_time_utc"] is None:
        postings = [row["trade_time"].date() for row in group.rows.values()]
        start = min(mirror_pairs._shift(min(days), -2 * mirror_pairs.DAY),
                    mirror_pairs._shift(min(postings), -mirror_pairs.PENDING_DAYS))
        end = max(mirror_pairs._shift(max(days), 2 * mirror_pairs.DAY),
                  mirror_pairs._shift(max(postings), mirror_pairs.PENDING_DAYS))
    if not pending_clock.outside_window(case_id, start, end):
        return None
    return {"policy": POLICY, "revision": mirror_pairs._model_revision(case_id),
            "group_key": mirror_pairs.group_key(ids), "records": len(ids),
            "basis": "closed_ledgers_forced_pair", "witnesses": sorted([s, n] for s, n, _ in sources.values())}


_QUESTION = ("哪条对侧原行和锚点是同一笔账面收付？R 后数字与工具的记录号一致。核对双方账号、原时刻、币种、金额、"
             "余额和独立引用，考虑组内每个竞争对手。仅同额、时间接近、同一流水号或排列顺序均不足。无法唯一确定选 DEFER。")


def _undecided(case_id, key, members, flow_id):
    """Whether the case still holds this very group, undecided. Under db._lock."""
    live = mirror_pairs.groups_for_rows(case_id, [flow_id])
    return bool(live and live[0]["group_key"] == key and live[0]["verdict"] is None
                and live[0]["member_ids"] == members and not live[0]["facts"].get("reciprocal_balance_gaps"))


def _ask(app, case_id, key, members, opened, revision, facts, *, oversize, require, body=None, owner=None,
         validate=None, check_only=False):
    """One undecided group's question, for an open card or in the background.

    ``opened`` is the record the user opened, or any member. ``require`` raises (404, 409) once whatever
    the question was asked for is gone; it runs under db._lock before every check of the originals."""
    position = registry.pair_position(key)

    def unavailable(code):
        if not check_only:
            digest = sha256(card_queue._json([POLICY, position, revision, code]).encode()).hexdigest()
            registry.record(case_id, "pair", position, binding_sha256=digest, reason=code,
                            outcome="over_budget" if code == "input_over_budget" else "undecided")
        return {"domain": "pair", "position": position, "state": "unresolved", **registry.why(code)}

    with db._lock:
        require()
        if oversize:
            return unavailable("input_over_budget")
        group = mirror_pairs._group_pairs(case_id, key)
        if not group or set(group.rows) != set(map(int, members)):
            return
        if len(members) == 2 and mirror_pairs.reopened(case_id, [group.rows]):
            return unavailable(_REOPENED)
        silent = facts.get("unnamed") == "no_number"
        classes = mirror_pairs._Classes(case_id) if silent or len(members) > 2 else None
        # What either print of a payment writes counts for it.
        if silent and not db.q_raw("""select 1 from flows where case_id=?
                and id in (select unnest(?::bigint[])) and trim(coalesce(
                    case when self_account=payer_account then payee_name else payer_name end,''))<>'' limit 1""",
                [case_id, [copy for flow_id in group.rows for copy in classes.of(flow_id)]]):
            return unavailable(_SILENT)
        # One posting on each side has its own bounded check of the unread rows (unread_postings).
        if (len(members) != 2 or not MODEL_PATH) and pending_clock.over_budget(case_id):
            return unavailable("input_over_budget")
        try:
            loaded = evidence_pair.load(case_id, members, neighbours=False)
            records = loaded.records
        except Unavailable:
            return unavailable(_MISSING)
        originals = evidence_pair.originals(case_id, records)
        if not originals:
            return unavailable(_MISSING)
        # One payment and one receipt make one question, whichever of the two was opened.
        [anchor_id] = group.payer_ids if len(members) == 2 and len(group.payer_ids) == 1 else [opened]
        options, targets = {}, {}
        for index, record in enumerate(records, 1):
            flow = int(record.id)
            entry = originals[flow][0]
            alias = f"R{index}"
            side = "付方账本" if flow in group.payer_ids else "收方账本"
            if flow == anchor_id:
                anchor = alias
                continue
            pair = (anchor_id, flow) if anchor_id in group.payer_ids else (flow, anchor_id)
            found = group.find(*pair)
            if found and not found["judged"]:
                options[alias] = f"{side} #{index}，原第 {entry['source_row']} 行"
                targets[alias] = pair
        taken_back = mirror_pairs.reopened(case_id, targets.values(), classes) if len(members) > 2 else ()
        for pair in taken_back:
            alias = next(alias for alias, target in targets.items() if set(target) == pair)
            del options[alias], targets[alias]
        if not targets:
            # In the background the position must end with a reason, or it would be asked for ever.
            return (unavailable(_REOPENED) if taken_back else
                    unavailable("pair_shape_unsupported") if owner is None else None)
        dossier, rows, asked = None, (), None
        if MODEL_PATH:
            choices, _ = card_queue._offer("", options)
            try:
                dossier, rows = evidence_pair.dossier(case_id, loaded, int(anchor[1:]) - 1, choices)
            except Unavailable:
                return unavailable(_MISSING)
            if dossier.over:
                return unavailable("input_over_budget")
            asked = evidence_pair.inquiry(dossier, anchor, choices, card_queue._ABSTAIN)
        scope = {"case_id": case_id, "analysis_revision": revision, "policy": mirror_pairs.POLICY,
                 "member_ids": members, "group_key": key}
        source = mirror_pairs._model_revision(case_id)

    def prove(code):
        with db._lock:
            require()
            if not _undecided(case_id, key, members, anchor_id):
                return None
            reread = evidence_pair.originals(case_id, records)
            if not reread or reread != originals:
                return None
            proof = _proof(case_id, group, targets[code], reread)
            if proof:
                return proof if proof["revision"] == source else None
            if len(members) != 2 or mirror_pairs._model_revision(case_id) != source:
                return None
            return pair_assessed.verify(case_id, group, targets[code], records, reread)

    def verify(code):
        if len(members) == 2:
            pair_assessed.prepare(case_id, group)
        # Two records are one transfer when the closed ledgers leave no other assignment (ledger_closure), or,
        # one on each side, when one closed ledger and both originals leave no other counterpart.
        held = prove(code)
        if isinstance(held, claims.Verified):
            return held
        if held:
            return claims.Verified("supported", claim="PAIR-SAME", path="ledger_closure")
        return claims.Verified("insufficient", claim="PAIR-SAME", reason="proof_failed")

    def publish(code, grant):
        proof = prove(code)
        if isinstance(proof, claims.Verified):
            if not claims.same_ground(grant.check, proof):
                return False
            proof = {"policy": pair_assessed.VERSION, "revision": source, "group_key": key, "records": 2,
                     "basis": proof.path, "level": "assessed", "claim": proof.claim, "path": proof.path,
                     "scope_digest": proof.scope_digest, "unit": calibration.unit_code(grant.entry),
                     "witnesses": sorted(map(list, proof.facts[0].places))}
        if not proof:
            return False
        pair = targets[code]
        result = mirror_pairs.decide(case_id, key, pair, "same", revision, scope="pair",
                                     actor="model", model_proof=proof)
        folded = mirror_pairs.groups_for_rows(case_id, [opened])
        if not folded or folded[0]["verdict"] != "same" or folded[0]["group_key"] != mirror_pairs.group_key(pair):
            return False
        if owner is not None:
            owner.pair_receipt.update(kind="mirror_pair", decision_id=result["decision_id"], position=position,
                                      anchor_id=str(opened), prior_revision=revision,
                                      analysis_revision=result["analysis_revision"], group_key=folded[0]["group_key"],
                                      member_ids=folded[0]["member_ids"])
        return True

    tools = {name: evidence_pair.TOOLS[name] for name in evidence_pair.REVIEW_TOOLS}
    return card_queue._schedule(
        app, "pair", position, body, revision, source, POLICY, dossier, _QUESTION, options, tools,
        {name: evidence_pair.schema(name, len(members)) for name in tools},
        scope, verify, publish, check_only=check_only, review_owner=owner, validate=validate,
        versions=(evidence_pair.DOSSIER, evidence_pair.VERSION, investigate.VERSION, investigate.VERDICT,
                  procedures.DELIVERY, procedures.digest(evidence_pair.PROCEDURE), pair_assessed.VERSION),
        inquiry=asked, rows=rows, precheck=True, model_path=MODEL_PATH, pending_reason=facts.get("reason"))


def schedule(app, case_id, canvas_id, anchor_id, card, *, check_only=False):
    """The question of an open card."""
    pending = next((g for g in card.get("mirror_groups", ()) if g["verdict"] is None
                    and str(anchor_id) in g["member_ids"]), None)
    if not pending:
        return
    key, members = pending["group_key"], pending["member_ids"]
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=card["review"]["token"])

    def require():
        return trace_review._require(body.review_token, case_id, canvas_id, anchor_id=anchor_id)

    with db._lock:
        current = require()
        if not pending["oversize"] and (not set(map(int, members)) <= current.flow_ids
                                        or key != mirror_pairs.group_key(members)):
            return
    return _ask(app, case_id, key, members, anchor_id, current.revision, pending["facts"],
                oversize=pending["oversize"], require=require, body=body, owner=current, check_only=check_only)


def feed(case_id):
    """The positions of this case's undecided groups, in the order they are asked in the background: those
    drawn on a canvas first, one payment and one receipt before larger groups, then by key. Reads the stored
    groups only, never an original. The pairs only an amount and a time bring together are left out
    (mirror_couples.look_alikes): nothing on them could tell a model which they are."""
    if not MODEL_PATH:
        return []
    rows = db.q_raw("""select g.group_key from mirror_groups g
        join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        left join (select distinct case_id,flow_id from tracked_flows where case_id=?) c
            on c.case_id=m.case_id and c.flow_id=m.flow_id
        where g.case_id=? and g.verdict is null and not coalesce(g.oversize,false)
            and json_extract_string(g.facts_json,'$.look_alike') is null
        group by g.group_key
        order by count(c.flow_id)=count(*) desc, count(c.flow_id)>0 desc, count(*)>2, g.group_key""",
                    [case_id, case_id])
    return [registry.pair_position(row["group_key"]) for row in rows]


def ask(app, case_id, position):
    """The background question of one position `feed` named, without a card. Returns the state a card's
    check does, or None when the group is gone or offers nothing to ask."""
    from ... import analysis_snapshot
    from ..cases import ServiceError

    key = position.removeprefix("group:")
    with db._lock:
        revision = analysis_snapshot.revision(case_id)
        stored = db.q_raw("""select m.flow_id from mirror_group_members m join mirror_groups g
            on g.case_id=m.case_id and g.group_key=m.group_key
            where m.case_id=? and m.group_key=? and g.verdict is null order by m.flow_id limit 1""", [case_id, key])
        if not stored:
            return
        first = int(stored[0]["flow_id"])
        live = next((g for g in mirror_pairs.groups_for_rows(case_id, [first]) if g["group_key"] == key), None)
        if live is None or live["verdict"] is not None:
            return

    def standing():
        with db._lock:
            return (analysis_snapshot.revision(case_id) == revision
                    and _undecided(case_id, key, live["member_ids"], first))

    def require():
        if analysis_snapshot.revision(case_id) != revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新")

    return _ask(app, case_id, key, live["member_ids"], first, revision, live["facts"],
                oversize=live.get("oversize", False), require=require, validate=standing)
