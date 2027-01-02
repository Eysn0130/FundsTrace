"""Read-only check of the single missing counterparty in a proved allocation.

A YES can support a role in one original row only. It never supplies a route,
changes an endpoint, or grants a write. Reopen the whole window even for YES.
"""
from decimal import Decimal
from hashlib import sha256
import re
from typing import NamedTuple
import unicodedata

from ... import account_keys, counterparty, db, reversal_spelling, source_ledger, table_import, transaction_time
from .. import imports, trace_review
from ..cases import ServiceError
from . import claims, counterparty_numbers as numbers, evidence, evidence_pair, evidence_trace
from . import investigate, registry, shown_text, trace_route


CLAIM = "TRACE-COUNTERPARTY"
POLICY = "trace-counterparty-role-v12"
QUESTION = ("规则已按余额及完整账簿核定各笔份额。本行缺少可用对手账号，其他原列有候选号码，不能只凭同额或号码形态确定归属。"
            "标出的号码是不是本行这笔钱的实际对方？只核原行的收付角色。"
            "只有一个外部号码也可能是代办人、编号或本方卡号。证据不足选 DEFER。")
claims.register_kinds({"trace_closed_shares", "trace_external_number", "trace_written_role"})
registry.register_reasons({"share_not_unique"}, kind="undecidable")
registry.register_reasons({
    "window_unavailable", "window_unproved", "role_not_unique", "role_unproved", "source_ambiguous",
    "endpoint_missing", "endpoint_conflict", "original_conflict", "direction_conflict", "number_missing",
    "number_not_unique", "number_ambiguous", "own_number_unproved", "third_party", "opposite_role",
    "not_account", "counter_ledger_conflict", "counter_ledger_unproved", "competing_ledger",
}, kind="improvable")
registry.register_reasons({"binding_invalid", "source_unavailable", "original_invalid", "citation_invalid",
                           "outside_limits", "rule_destination"})


class Prepared(NamedTuple):
    reason: str | None = None
    row: evidence_trace.CounterpartyRow | None = None
    dossier: evidence.Dossier | None = None
    spec: investigate.VerdictSpec | None = None
    scope: dict | None = None
    digest: str | None = None
    places: tuple = ()
    role_places: tuple = ()
    proposal_only: bool = True
    own_codes: tuple = ()
    sources: tuple = ()

    def cites_original(self, verdict, reads):
        """An exclusion needs the candidate and a verified own cell, on the original row."""
        if verdict is None or len(verdict.excluded) != 1:
            return False
        [(rival, why, refs)] = verdict.excluded
        [code] = self.spec.requires["YES"]
        if (rival != "own:self" or why != "account_differs" or code not in verdict.basis or code not in refs
                or not set(refs).intersection(self.own_codes) or not set(refs) <= {*self.own_codes, code}):
            return False
        # All citations, including optional reasons, must be in the same
        # delivered original. An obsolete or unknown code grants no proof.
        codes = set(verdict.basis).union(refs)
        if not codes <= self.dossier.refs.keys():
            return False
        needed = {self.dossier.refs[c] for c in codes}
        return any(name == "original_role_cells" and needed <= set(places) for name, _, places in reads)


def _hash(value):
    return sha256(evidence._dump(value).encode()).hexdigest()


def _gap(case_id, window):
    # The question is who the missing party is, also where the rule needs no name to place the debit.
    result = trace_route.rule_result(case_id, window._replace(
        peers=dict.fromkeys(window.peers, trace_route.UNVERIFIED)))
    if not result:
        raise evidence.Unavailable("window_unproved")
    if result["result"] == "destination":
        raise evidence.Unavailable("rule_destination")
    proof = result["proof"]
    expected = [(str(r["id"]), str(r["amount"]), str(r["amount"])) for r in window.rows[1:]]
    if (result["result"] != "range" or proof["basis"] != "balance_certain"
            or proof["lower"] != proof["upper"] or proof["lower"] != proof["total"]
            or [(p["flow_id"], p["lower"], p["upper"]) for p in proof["allocations"]] != expected):
        raise evidence.Unavailable("share_not_unique")
    gaps = []
    for i, row in enumerate(window.rows):
        verdict = window.verdicts[row["id"]]
        if verdict["evidence_status"] == "supported":
            peer = "payee_account" if i else "payer_account"
            if not row[peer] or account_keys.unusable_identifier(row["raw_" + peer]):
                raise evidence.Unavailable("endpoint_missing")
        elif (verdict["evidence_status"] == "insufficient" and verdict["reason"] == "counterparty_role_unproven"
              and verdict["record"]):
            gaps.append(row)
        else:
            raise evidence.Unavailable("endpoint_conflict")
    if len(gaps) != 1:
        raise evidence.Unavailable("role_not_unique")
    return gaps[0], proof


def _original(case_id, record):
    found = evidence_pair.originals(case_id, [record], allow_document_header=True)
    if not found:
        raise evidence.Unavailable("source_unavailable")
    entry, cells, raw = found[int(record.id)]
    # A second copy with the same posting can have different, unmapped text.
    copies = trace_review._locators(case_id, [int(record.id)], include_ledger=True, every_source=True)
    if any((e["member_sha256"], e["source_row"], e["header_scope"]) !=
           (entry["member_sha256"], entry["source_row"], entry["header_scope"]) for e in copies):
        raise evidence.Unavailable("source_ambiguous")
    book = source_ledger.validate(entry["ledger_evidence"])
    columns = table_import._candidates([h or "" for _, h, _ in raw], entry["parser_version"])
    values = [v or "" for _, _, v in raw]
    money = columns.get("amount") or columns.get("income_amt" if record.way == "in" else "expense_amt")
    if not money or len(money) != 1:
        raise evidence.Unavailable("original_conflict")
    amount, error = table_import._money(values[money[0]["index"]], money[0])
    if (book["kind"] != "financial" or book["reported_status"] not in {"unknown", "source_reported_success"}
            or book["direction"] != record.way or book["row"]["amount"] != record.amount
            or error or amount is None or amount.copy_abs() != Decimal(record.amount)
            or transaction_time.clock(book["row"]) != record.time
            or book["row"]["self_account"] != evidence_trace._own_number(record)
            or not record.currency or source_ledger.currency_of(book) != record.currency
            or table_import._written_currency(values, columns) != book["source_currency"]
            or table_import._written_direction(values, columns) != record.way
            or not any(c["fields"] in (["self_account"], ["self_card"]) and c["present"]
                       and table_import._text(c["value"]) == book["row"]["self_account"] for c in cells)):
        raise evidence.Unavailable("original_conflict")
    return entry, cells, raw


def _compact(text):
    return "".join(unicodedata.normalize("NFKC", text or "").split())


_AGENT = re.compile(reversal_spelling.pattern("代付|代收|代发|代扣|代缴|委托|经办|垫付|代理|代办|代转|第三方|冲正|冲销|抹账|红冲|撤销|失败|代為|代为"))
_OTHER = re.compile("订单|单号|流水|凭证|批次|终端|参考|商户号|证件|身份证|手机|电话|编号|序号")


def _role(row, cells):
    """Require an affirmative statement in the direction of this posting, covering the entire cell."""
    if any(_AGENT.search(_compact(text)) for _, heading, value in row.cells if value for text in (heading, value)):
        raise evidence.Unavailable("third_party")
    _, heading, value = row.cells[row.candidate - 1]
    text = evidence_trace._asked_text(row)
    key = account_keys.spelling_key(text)
    if (_OTHER.search(_compact(heading) + _compact(value))
            or any(_OTHER.search(_compact(h)) and evidence_trace._contains(v, key) for _, h, v in row.cells)):
        raise evidence.Unavailable("not_account")
    before, after = _compact(value[:row.start]), _compact(value[row.end:])
    if numbers.ROLE["in" if row.way == "out" else "out"].fullmatch(before):
        raise evidence.Unavailable("opposite_role")
    return (not after and numbers.ROLE[row.way].fullmatch(before) is not None
            and not re.fullmatch("1[3-9][0-9]{9}", key)
            and cells[row.candidate - 1]["fields"] in (["summary"], ["remarks"]))


def _competition(case_id, record, text, own):
    """Check the tool's whole mirror horizon and competing books, never the tool's displayed prefix."""
    try:
        ledger = numbers.ledger_key(case_id, text)
    except ValueError:
        raise evidence.Unavailable("number_ambiguous") from None
    mirrors, witness = (), None
    if ledger:
        _, mirrors = evidence_trace.mirrors(case_id, record._replace(counterpart=ledger))
        if len(mirrors) != 1 or numbers.names_us(case_id, record, mirrors[0]) != "us":
            raise evidence.Unavailable("counter_ledger_conflict")
        mirror = mirrors[0]
        entry, cells, _ = _original(case_id, mirror)
        if (account_keys.spelling_key(text) not in numbers.own_numbers(case_id, mirror, originals_only=True)
                or any(_AGENT.search(_compact(c["value"])) for c in cells)
                or not any(c["fields"] in (["counter_account"], ["counter_card"])
                           and account_keys.spelling_key(c["value"]) in own for c in cells)):
            raise evidence.Unavailable("counter_ledger_unproved")
        witness = (entry["sha256"], entry["member_sha256"], entry["source_row"], mirror.id)
    # Other ledgers may name our card or another spelling outside the strict balance window.
    days = max(span for _, span in evidence_trace._SPANS.values())
    rivals = db.q_raw("""select id,raw_payer_account,raw_payee_account,payer_account,payee_account,self_account
        from effective_flows where case_id=? and currency=? and amount=cast(? as decimal(18,2))
          and id<>? and (trade_time is null or abs(datediff('day',trade_time,cast(? as date)))<=?)""",
        [case_id, record.currency, record.amount, int(record.id), record.wall.date(), days])
    peer = "payer_account" if record.way == "out" else "payee_account"
    for rival in rivals:
        if mirrors and str(rival["id"]) == mirrors[0].id:
            continue
        if rival["self_account"] == record.account:
            continue
        # Both the original and the projected endpoint must rule us out.
        # A padded spelling of any own alias is unknown, never a different payer.
        if not all(numbers.excludes_own(rival[k], own) for k in (peer, "raw_" + peer)):
            raise evidence.Unavailable("competing_ledger")
    return tuple(item.source for item in mirrors), witness, [r["id"] for r in rivals]


def _sources(case_id, window, rivals, occurrences):
    # Bind all copies of the allocation, plus records that the two lookup
    # tools can return. A display limit must not trim the evidence scope.
    ids = [row["id"] for row in window.rows] + rivals
    named = {place[0] for place, _ in occurrences}
    rows = db.q_raw("""select source_id,sha256 from import_sources where case_id=? and
        (source_id in (select unnest(?::varchar[])) or source_id in (
            select source_id from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[]))))
        order by source_id""", [case_id, list(named), case_id, ids])
    return tuple((r["source_id"], r["sha256"]) for r in rows)


def _prepare(case_id, anchor_id, revision):
    if evidence_pair._revision(case_id) != revision:
        return Prepared("stale")
    window = trace_route._read(case_id, anchor_id, revision)
    if not window:
        return Prepared("window_unavailable")
    gap, proof = _gap(case_id, window)
    [record] = evidence_pair.load(case_id, [str(gap["id"])], neighbours=False).records
    if record.way != ("in" if gap["id"] == anchor_id else "out"):
        return Prepared("direction_conflict")
    original = _original(case_id, record)
    entry, cells, raw = original
    own = numbers.own_numbers(case_id, record)
    peer = "payee" if record.way == "out" else "payer"
    listed = numbers._from_original(case_id, original, own, holder=gap[peer + "_name"])
    if listed is None:
        return Prepared("number_ambiguous")
    if len(listed) != 1:
        return Prepared("number_not_unique" if listed else "number_missing")
    [number] = listed
    row = evidence_trace.CounterpartyRow(entry["member_path"], int(entry["header_scope"]), entry["source_row"],
        record.source, raw, number.column, number.start, number.end, evidence_trace._own_number(record),
        record.way, record.amount, record.currency, evidence_pair._when(record))
    text = evidence_trace._asked_text(row)
    key = account_keys.spelling_key(text)
    if numbers.multiple_accounts(text):
        return Prepared("number_not_unique")
    # A failed exact lookup is not evidence against own:self. In particular,
    # spreadsheet formatting may add or drop leading zeros on any alias.
    if (not key or not own or account_keys.unusable_identifier(row.own_number)
            or not numbers.excludes_own(text, own | {row.own_number})):
        return Prepared("own_number_unproved")
    if number.reused:
        return Prepared("number_reused")
    if numbers.disputed(case_id, own | {key}):
        return Prepared("number_ambiguous")
    if any(counterparty.given(value) and trace_review._identifier_match(value, text) != "same"
           for value in (gap["raw_" + peer + "_account"], record.counterpart, gap[peer + "_card"])):
        return Prepared("endpoint_conflict")
    definite = _role(row, cells)
    occurrences = evidence_trace.number_occurrences(case_id, text, aliases=own, bind_sources=True)
    if any(group == "cells" for _, group in occurrences):
        return Prepared("not_account")
    mirrors, witness, rivals = _competition(case_id, record, text, own)
    dossier = evidence_trace.counterparty_dossier(row)
    if dossier.over:
        return Prepared("input_over_budget")
    scope = {"case_id": case_id, "analysis_revision": revision, "anchor_id": str(anchor_id),
             "record_id": record.id, "candidate": [row.candidate, row.start, row.end]}
    places = window.cited + mirrors
    roles = tuple((*row.place, c["column"]) for c in cells if c["present"] and c["value"]
                  and c["fields"] in (["self_account"], ["self_card"], ["direction"]))
    sources = _sources(case_id, window, rivals, occurrences)
    digest = _hash([scope, window.digest, proof, places, roles, sorted(own), witness, dossier.digest, definite, sources])
    own_codes = tuple(f"C{c['column']}" for c in cells if c["present"] and c["value"]
                      and c["fields"] in (["self_account"], ["self_card"])
                      and account_keys.spelling_key(c["value"]) in own)
    return Prepared(row=row, dossier=dossier, spec=evidence_trace.counterparty_spec(row, dossier),
                    scope=scope, digest=digest, places=places, role_places=roles, proposal_only=not definite,
                    own_codes=own_codes, sources=sources)


def prepare(case_id, anchor_id, revision):
    """Return a bound question or a refusal without any original material."""
    if (type(case_id) is not int or not 0 < case_id < 2 ** 63 or type(anchor_id) not in (str, int)
            or not evidence_pair._valid_id(str(anchor_id)) or not isinstance(revision, str)):
        return Prepared("binding_invalid")
    with db.read_lock():
        try:
            return _prepare(case_id, int(anchor_id), revision)
        except evidence.Unavailable as exc:
            return Prepared(exc.args[0])
        except ServiceError as exc:
            if exc.status not in (404, 409):
                raise
            return Prepared("source_unavailable")
        except ValueError:
            return Prepared("original_invalid")


def verify(case_id, anchor_id, revision, digest, choice):
    """Check the option against freshly read evidence, independent of any vote, comment or caller's cells."""
    fresh = prepare(case_id, anchor_id, revision)
    if fresh.reason:
        return claims.Verified("insufficient", CLAIM, reason=fresh.reason)
    if not isinstance(digest, str) or fresh.digest != digest or not _originals_live(case_id, fresh.sources):
        return claims.Verified("insufficient", CLAIM, reason="evidence_changed")
    if type(choice) is not str or choice != "YES" or fresh.proposal_only:
        return claims.Verified("insufficient", CLAIM, reason="role_unproved", scope_digest=digest)
    row = fresh.row
    [code] = fresh.spec.requires["YES"]
    place = (*row.place, row.candidate)
    rivals = tuple(evidence_trace.counterparty_competition(row))
    if fresh.dossier.refs.get(code) != place or fresh.spec.against["YES"] != rivals or rivals != ("own:self",):
        return claims.Verified("insufficient", CLAIM, reason="citation_invalid")
    scope = claims.Fact("trace_closed_shares", fresh.places, {"records": len(fresh.places)}, digest)
    external = claims.Fact("trace_external_number", (place, *fresh.role_places), {"external": 1}, digest)
    role = claims.Fact("trace_written_role", (place,), {"roles": 1}, fresh.dossier.digest)
    return claims.Verified("supported", CLAIM, path="written_role", facts=(scope, external, role),
                           exclusions=(claims.Exclusion("own:self", external),), scope_digest=digest)


def _role_cells(prepared, active):
    """Return only cells of the one grant. Rebuild the whole competition before exposing even one value."""
    def read(binding, target):
        if target or {k: v for k, v in binding.items() if k != "seen"} != prepared.scope or not active():
            raise evidence.Unavailable("stale")
        fresh = prepare(binding["case_id"], binding["anchor_id"], binding["analysis_revision"])
        if fresh.reason or fresh.digest != prepared.digest or not active():
            raise evidence.Unavailable("stale")
        row = fresh.row
        granted = {row.candidate, *(place[-1] for place in fresh.role_places)}
        cells = [cell for cell in row.cells if cell[0] in granted]
        # The cell of the number asked about is the evidence; an own number or a flag is shown where it is
        # one; nothing else of the row's text is (`evidence_trace._listed`).
        options = evidence_trace.COUNTERPARTY_OPTIONS
        listed = evidence_trace._listed(cells, (*options, *options.values()), asked=row.candidate)
        text = evidence._dump({"表头行": row.header_row, "原行": row.line, "列号、表头、原值": listed})
        if len(text) > evidence_trace.LIST:
            raise evidence.Unavailable("input_over_budget")
        # The candidate and the independently bound own identifier must
        # both be in the same actual delivery, not just read internally: a cell whose own text was not
        # shown was not delivered.
        values = {f"C{column}" for (column, _, value), (_c, _h, seen) in zip(cells, listed)
                  if value is not None and str(value).strip() and seen == value and seen != shown_text.MARK}
        if (f"C{row.candidate}" not in values or not values.intersection(fresh.own_codes)
                or len(cells) != len(granted) or {c[0] for c in cells} != granted):
            raise evidence.Unavailable("binding_invalid")
        places = tuple((*row.place, column) for column, _, _ in cells if f"C{column}" in values)
        return evidence.OriginalCells(text, {"cells": len(places)}, places, False)

    return evidence.Tool(evidence_trace.LIST, read, "从同一份原件重读本行标出号码、本方账号或卡号和收付标志的原格。",
                         {"type": "object", "properties": {}, "required": [], "additionalProperties": False})


def _originals_live(case_id, sources):
    """A live analysis revision alone cannot attest to retained bytes."""
    try:
        for source_id, digest in sources:
            with db.read_lock():
                original = imports._registered_original(case_id, source_id)
            if original["active_batch_id"] is None or original["sha256"] != digest:
                return False
            imports._source(original)
    except ServiceError:
        return False
    return bool(sources)


def schedule(app, case_id, canvas_id, anchor_id, revision, ticket, owner, active, *, check_only):
    """The model may examine a disputed role, never turn a share into a destination on that authority."""
    from . import card_queue, procedures

    prepared = prepare(case_id, anchor_id, revision)
    if prepared.reason or prepared.proposal_only or not prepared.own_codes:
        return
    spec, dossier = prepared.spec, prepared.dossier
    procedure = procedures.digest(spec.procedure)

    def live():
        # The card or ticket can expire while the files are being read.
        return active() and _originals_live(case_id, prepared.sources) and active()

    tools = {**evidence_trace.COUNTERPARTY_TOOLS, "original_role_cells": _role_cells(prepared, live)}
    binding = _hash([prepared.digest, ticket["ticket"]])
    return card_queue._schedule(
        app, "trace", registry.trace_position(canvas_id, anchor_id, "target"), None, revision, binding, POLICY,
        dossier, QUESTION, evidence_trace.COUNTERPARTY_OPTIONS, tools,
        {name: tool.target_schema for name, tool in tools.items()}, prepared.scope,
        lambda code: verify(case_id, anchor_id, revision, prepared.digest, code), None,
        check_only=check_only, review_owner=owner, validate=live,
        versions=(dossier.version, evidence_trace.VERSION, investigate.VERSION, investigate.VERDICT,
                  procedures.DELIVERY, procedure), inquiry=prepared)
