"""A pending two-ledger card asks for the anchor's other original posting.

The model may nominate one row. The verifier must still account for every
posting in both ledgers, without assuming the suggested matching is right.
"""
from decimal import Decimal
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from ... import (account_keys, balance_chain, counterparty, db, feedback_import, mirror_pairs,
                 table_import, time_precision, transaction_time)
from .. import trace_review
from . import card_queue, claims, evidence_pair, investigate, pending_clock, registry
from .evidence import Unavailable

POLICY = "mirror-group-correspondence-v4"
_MISSING = "pair_original_unavailable"
registry.register_reasons({_MISSING}, kind="improvable")
# Whether a model's answer could ever be adopted here. Its check (_proof: both ledgers closed, one full
# assignment) is the rules' own closure, so a group still pending fails it whatever a model answers: no
# question is asked (ruling of 2026-12-17). The machinery stays, for a check of the model's own.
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
            or ledger.get("source_currency") != row["currency"]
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
                       or other["trade_no"] and other["trade_no"] in (row["summary"] or "")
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


_POSTING_FIELDS = frozenset({
    "self_account", "counter_account", "self_card", "counter_card", "payer_account", "payee_account",
    "trade_time", "time_part", "direction", "amount", "income_amt", "expense_amt", "currency", "balance",
    "trade_no", "voucher_reference", "summary", "remark", "status", "transaction_type", "posting_order",
})


def _compact(records, originals, payer_ids, anchor):
    """Keep all competing postings. Share only identical physical column layouts of the same member."""
    keys, tables, rows = {}, {}, {}
    for index, record in enumerate(records, 1):
        flow = int(record.id)
        loc, cells, raw = originals[flow]
        selected = [triple for triple, cell in zip(raw, cells)
                    if _POSTING_FIELDS.intersection(cell["fields"]) or
                    (record.trade_no and triple[2] and triple[2].strip() == record.trade_no)]
        headings = tuple((column, heading) for column, heading, _ in selected)
        key = (loc["source_id"], loc["member_path"], loc["header_scope"], headings)
        table = keys.setdefault(key, len(keys) + 1)
        tables[table] = {"成员": loc["member_path"], "工作表": loc["sheet"],
                         "表头行": int(loc["header_scope"]), "列号和表头": headings}
        rows[f"R{index}"] = [table, loc["source_row"], "付" if flow in payer_ids else "收",
                             [value for _, _, value in selected]]
    return {"锚点": anchor, "表": tables, "账簿原行": rows,
            "行格式": "表号、原行、账本侧别、按该表所列顺序的原值。仅列交易相关列，缺格为 null。"}


def schedule(app, case_id, canvas_id, anchor_id, card, *, check_only=False):
    pending = next((g for g in card.get("mirror_groups", ()) if g["verdict"] is None
                    and str(anchor_id) in g["member_ids"]), None)
    if not pending:
        return
    key, members = pending["group_key"], pending["member_ids"]
    position = registry.pair_position(key)
    body = SimpleNamespace(anchor_id=anchor_id, canvas_id=canvas_id, review_token=card["review"]["token"])

    def unavailable(reason):
        if not check_only:
            digest = sha256(card_queue._json([POLICY, position, current.revision, reason]).encode()).hexdigest()
            registry.record(case_id, "pair", position, binding_sha256=digest, reason=reason,
                            outcome="over_budget" if reason == "input_over_budget" else "undecided")
        return {"domain": "pair", "position": position, "state": "unresolved"}

    with db._lock:
        current = trace_review._require(body.review_token, case_id, canvas_id, anchor_id=anchor_id)
        if pending["oversize"]:
            return unavailable("input_over_budget")
        if not set(map(int, members)) <= current.flow_ids or key != mirror_pairs.group_key(members):
            return
        group = mirror_pairs._group_pairs(case_id, key)
        if not group or set(group.rows) != set(map(int, members)):
            return
        if pending_clock.over_budget(case_id):
            return unavailable("input_over_budget")
        try:
            records = evidence_pair.load(case_id, members, neighbours=False).records
        except Unavailable:
            return unavailable(_MISSING)
        originals = evidence_pair.originals(case_id, records)
        if not originals:
            return unavailable(_MISSING)
        packet, options, targets = _question(records, originals, group, anchor_id)
        if not targets:
            return
        scope = {"case_id": case_id, "analysis_revision": current.revision, "policy": mirror_pairs.POLICY,
                 "member_ids": members, "group_key": key}
        source = mirror_pairs._model_revision(case_id)

    def prove(code):
        with db._lock:
            trace_review._require(body.review_token, case_id, canvas_id, anchor_id=anchor_id)
            live = mirror_pairs.groups_for_rows(case_id, [anchor_id])
            if (not live or live[0]["group_key"] != key or live[0]["verdict"] is not None
                    or live[0]["member_ids"] != members or live[0]["facts"].get("reciprocal_balance_gaps")):
                return None
            reread = evidence_pair.originals(case_id, records)
            if not reread or reread != originals:
                return None
            proof = _proof(case_id, group, targets[code], reread)
            return proof if proof and proof["revision"] == source else None

    def verify(code):
        # Two records are one transfer when the closed ledgers leave no other assignment (ledger_closure).
        if prove(code):
            return claims.Verified("supported", claim="PAIR-SAME", path="ledger_closure")
        return claims.Verified("insufficient", claim="PAIR-SAME", reason="proof_failed")

    def publish(code):
        proof = prove(code)
        if not proof:
            return False
        pair = targets[code]
        result = mirror_pairs.decide(case_id, key, pair, "same", current.revision, scope="pair",
                                     actor="model", model_proof=proof)
        folded = mirror_pairs.groups_for_rows(case_id, [anchor_id])
        if not folded or folded[0]["verdict"] != "same" or folded[0]["group_key"] != mirror_pairs.group_key(pair):
            return False
        current.pair_receipt.update(kind="mirror_pair", decision_id=result["decision_id"], position=position,
                                    anchor_id=str(anchor_id), prior_revision=current.revision,
                                    analysis_revision=result["analysis_revision"], group_key=folded[0]["group_key"],
                                    member_ids=folded[0]["member_ids"])
        return True

    return card_queue._schedule(
        app, "pair", position, body, current.revision, source, POLICY, packet, _QUESTION, options, evidence_pair.TOOLS,
        {name: evidence_pair.schema(name, len(members)) for name in evidence_pair.TOOLS},
        scope, verify, publish, check_only=check_only, review_owner=current,
        versions=(evidence_pair.VERSION, investigate.VERSION),
        model_path=MODEL_PATH, pending_reason=pending["facts"].get("reason"))


# The card and the background ask the same question of a group, about the same originals.
_QUESTION = ("哪条对侧原行和锚点是同一笔账面收付？R 后数字与工具的记录号一致。核对双方账号、原时刻、币种、金额、"
             "余额和独立引用，考虑组内每个竞争对手。仅同额、时间接近、同一流水号或排列顺序均不足。无法唯一确定选 DEFER。")


def _question(records, originals, group, anchor_id):
    """The packet, the options and the pair each option names, for one anchor of a group."""
    materials, options, targets = {}, {}, {}
    anchor = None
    for index, record in enumerate(records, 1):
        flow = int(record.id)
        entry, _, raw = originals[flow]
        alias = f"R{index}"
        side = "付方账本" if flow in group.payer_ids else "收方账本"
        materials[alias] = {"侧别": side, "文件": entry["filename"], "成员": entry["member_path"],
                            "工作表": entry["sheet"], "表头行": int(entry["header_scope"]),
                            "原行": entry["source_row"], "列号、表头、原值": raw}
        if flow == anchor_id:
            anchor = alias
            continue
        pair = (anchor_id, flow) if anchor_id in group.payer_ids else (flow, anchor_id)
        found = group.find(*pair)
        if found and not found["judged"]:
            options[alias] = f"{side} #{index}，原第 {entry['source_row']} 行"
            targets[alias] = pair
    packet = {"锚点": anchor, "账簿原行": materials}
    _, over_budget = card_queue._offer(card_queue._json(packet), options)
    if over_budget:
        packet = _compact(records, originals, group.payer_ids, anchor)
    return packet, options, targets


# -- Background: the groups the rules left, asked without a review card.

def _background_order(case_id):
    """The case's undecided groups: those with a member on the most recently saved canvas first, then the
    rest, each part by group key."""
    rows = db.q_raw("""select g.group_key, exists(
            select 1 from mirror_group_members m join tracked_flows t
              on t.case_id=m.case_id and t.flow_id=m.flow_id
             where m.case_id=g.case_id and m.group_key=g.group_key
               and t.canvas_id=(select id from canvases where case_id=? order by updated_at desc, id desc limit 1)) shown
        from mirror_groups g where g.case_id=? and g.verdict is null and not g.oversize
        order by g.group_key""", [case_id, case_id])
    return [row["group_key"] for row in rows if row["shown"]] + [row["group_key"] for row in rows if not row["shown"]]


def enqueue_pending(case_id):
    """After a writer committed a change to this case's sources: queue every group the rules left
    undecided, in each running application that serves models (`apps.serve`), on a thread of its own so the
    writer never waits for it (`apps.start`: one per case, a later trigger merged into one more round).
    Never inside a transaction: it may still roll back, and its owner calls this once it has committed.
    Never raises: a failure is the background work's, recorded under its own name, never the writer's."""
    from ... import db as database, diagnostics
    from .. import decisions
    from . import apps

    try:
        if getattr(database._transaction_state, "depth", 0):
            return
        if not any(decisions.runtime_present(app.state) for app in apps.served()):
            return
        return apps.start(case_id, _ask_pending, "pair-background")
    except Exception as error:
        diagnostics.record("pair_background_failed", error=error)


def _ask_pending(case_id):
    """One round over the case's undecided groups. Ends at the next group once the database is about to
    close; what it was reading then is not a failure."""
    from ... import diagnostics
    from .. import decisions
    from . import apps

    try:
        for key in _background_order(case_id):
            for app in apps.served():
                if apps.stopping():
                    return
                if decisions.runtime_present(app.state):
                    background(app, case_id, key)
    except Exception as error:
        if not apps.stopping():
            diagnostics.record("pair_background_failed", error=error)


def background(app, case_id, key):
    """Ask one undecided group in the background, anchored on its first paying record. Its state reads
    from the case's decision status: pending at `group:<key>` while queued or running, ended there with a
    reason when no answer could be adopted, and gone (the group folded, the analysis revision changed)
    once adopted. Returns that state, as a card's check does, or None when nothing could be asked."""
    from fastapi import HTTPException

    from ... import analysis_snapshot

    position = registry.pair_position(key)
    with db._lock:
        revision = analysis_snapshot.revision(case_id)
        group = mirror_pairs._group_pairs(case_id, key)
        if not group or not group.payer_ids or key != mirror_pairs.group_key(group.rows):
            return
        members = sorted(map(str, group.rows), key=int)
        anchor_id = min(group.payer_ids)
        live = mirror_pairs.groups_for_rows(case_id, [anchor_id])
        if not live or live[0]["group_key"] != key or live[0]["verdict"] is not None:
            return
        reason = live[0]["facts"].get("reason")
        source = mirror_pairs._model_revision(case_id)
        if not MODEL_PATH:
            # No check of the model's own here: nothing is read or queued, the group keeps its rule reason.
            return card_queue._schedule(
                app, "pair", position, None, revision, source, POLICY, {}, _QUESTION, {}, {}, {},
                {"case_id": case_id}, None, None, check_only=False, review_owner=None,
                model_path=False, pending_reason=reason)
        if pending_clock.over_budget(case_id):
            return _ended(case_id, position, revision, "input_over_budget")
        try:
            records = evidence_pair.load(case_id, members, neighbours=False).records
        except Unavailable:
            return _ended(case_id, position, revision, _MISSING)
        originals = evidence_pair.originals(case_id, records)
        if not originals:
            return _ended(case_id, position, revision, _MISSING)
        packet, options, targets = _question(records, originals, group, anchor_id)
        if not targets:
            return
        scope = {"case_id": case_id, "analysis_revision": revision, "policy": mirror_pairs.POLICY,
                 "member_ids": members, "group_key": key}

    def standing():
        # Under db._lock: the same analysis and the same undecided group, with the same members.
        if analysis_snapshot.revision(case_id) != revision:
            return False
        found = mirror_pairs.groups_for_rows(case_id, [anchor_id])
        return bool(found and found[0]["group_key"] == key and found[0]["verdict"] is None
                    and found[0]["member_ids"] == members and not found[0]["facts"].get("reciprocal_balance_gaps"))

    def active():
        with db._lock:
            try:
                return standing()
            except HTTPException:
                return False

    def prove(code):
        with db._lock:
            if not standing():
                return None
            reread = evidence_pair.originals(case_id, records)
            if not reread or reread != originals:
                return None
            proof = _proof(case_id, group, targets[code], reread)
            return proof if proof and proof["revision"] == source else None

    def verify(code):
        if prove(code):
            return claims.Verified("supported", claim="PAIR-SAME", path="ledger_closure")
        return claims.Verified("insufficient", claim="PAIR-SAME", reason="proof_failed")

    def publish(code):
        proof = prove(code)
        if not proof:
            return False
        pair = targets[code]
        mirror_pairs.decide(case_id, key, pair, "same", revision, scope="pair", actor="model", model_proof=proof)
        folded = mirror_pairs.groups_for_rows(case_id, [anchor_id])
        return bool(folded and folded[0]["verdict"] == "same" and folded[0]["group_key"] == mirror_pairs.group_key(pair))

    return card_queue._schedule(
        app, "pair", position, None, revision, source, POLICY, packet, _QUESTION, options, evidence_pair.TOOLS,
        {name: evidence_pair.schema(name, len(members)) for name in evidence_pair.TOOLS},
        scope, verify, publish, check_only=False, review_owner=None, validate=active,
        versions=(evidence_pair.VERSION, investigate.VERSION), model_path=True, pending_reason=reason)


def _ended(case_id, position, revision, reason):
    """A group that cannot be asked: its reason is recorded where the decision status reads it."""
    digest = sha256(card_queue._json([POLICY, position, revision, reason]).encode()).hexdigest()
    registry.record(case_id, "pair", position, binding_sha256=digest, reason=reason,
                    outcome="over_budget" if reason == "input_over_budget" else "undecided")
    return {"domain": "pair", "position": position, "state": "unresolved"}
