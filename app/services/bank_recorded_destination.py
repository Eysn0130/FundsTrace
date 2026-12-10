"""Order original observations in an active, registered single bank statement."""
import csv
from datetime import time, timedelta
from decimal import Decimal
from hashlib import file_digest
import re
import zipfile

from .. import db, import_originals, table_import, transaction_time
from . import imports
from .cases import ServiceError


# Independent type information comes from the frozen import receipt and the
# complete original header. The split-clock workbook has different roles.
_BANK_SPLIT_CLOCK = {
    "owner": ("self_account", "交易账号"), "clock": ("trade_time", "交易时间"),
    "date": ("trade_time", "交易日期"), "direction": ("direction", "收付标志"),
    "amount": ("amount", "交易金额"), "currency": ("currency", "交易币种"),
    "peer": ("counter_account", "交易对手账卡号"), "peer_name": ("counter_name", "对手户名"),
    "status": ("status", "交易是否成功"),
}
_BANK_UNIFORM = {
    "owner": ("self_account", "本方账号"), "clock": ("trade_time", "交易时间"),
    "direction": ("direction", "借贷标志"), "amount": ("amount", "交易金额"),
    "currency": ("currency", "币种"), "peer": ("counter_account", "交易对方账号"),
    "peer_card": ("counter_card", "交易对方卡号"),
    "peer_name": ("counter_name", "交易对方名称"), "status": ("status", "交易是否成功"),
}
_BOOK = re.compile(r"[0-9]{1,128}\Z")
_EXPLICIT_FRACTION = re.compile(r"\.([0-9]{1,6})\Z")
_MAX_ROWS = 100_000
_MAX_INPUT_BYTES = 32 * 1024 * 1024
_XLSX_VALUE_BUDGET = 16 * 1024 * 1024
_MAX_QUOTED_ROWS = 12
_DAY = timedelta(days=1)
_FAILED_SOURCE_VALUES = frozenset(("失败", "交易失败", "failed", "failure", "不成功"))


def _roles(document, evidence, schema, expected, *, blank_tail=False):
    headings = document.get("columns", ())
    width = len(expected)
    if blank_tail and width < len(headings) <= width + 2:
        if headings[width:] != table_import._columns([""] * len(headings))[width:]:
            return None
        headings = headings[:width]
    if (document.get("mode") != "B" or document.get("header_rows") != [1]
            or len(headings) != width or frozenset(headings) != expected):
        return None
    columns = {role: headings.index(label) + 1 for role, (_, label) in schema.items()}
    split_clock = "date" in schema
    if split_clock:
        columns["peer_context"] = headings.index("已调取账号对手身份") + 1
    fields = {field for field, _ in schema.values()}
    # Same-class own columns (identity_complement, I1) are further witnesses
    # of the owner role, not a different owner column: the owner claim keeps
    # its own column and basis, counted alone.
    same_class = {r["field"] for r in evidence if r.get("header_row") == "1" and r.get("basis") == "same_class_identity"}
    claims = [(r["field"], r["column"], r["column_index"],
               "1" if r["field"] in same_class and r["field"] in {"self_account", "self_card"} else r["candidate_count"],
               r["unit_factor"], r["basis"])
              for r in evidence if r.get("header_row") == "1" and r.get("field") in fields
              and r.get("basis") != "same_class_identity"]
    expected_claims = {(field, heading, str(columns[role]), "2" if split_clock and field == "trade_time" else "1",
                        "1", "explicit_identity_role" if role == "peer_card" else "exact_header_alias")
                       for role, (field, heading) in schema.items()}
    return columns if len(claims) == len(expected_claims) and set(claims) == expected_claims else None


def _wall_clock(value, extra_date=None):
    """(start, length) of a reported clock without an offset.

    A date, or a 00:00:00 that may be a dropped time of day (time_precision.of),
    spans its whole day: against a record of that day its order is unknown.
    """
    text = value.strip()
    dated = table_import._date_only(text)
    if not dated and not table_import._TRADE_DATED_SECONDS.search(text):
        return None
    stamp = table_import._time(text)
    if stamp is None:
        return None
    if extra_date is not None and extra_date.strip():
        date = table_import._time(extra_date)
        if not table_import._date_only(extra_date) or date is None or date.date() != stamp.date():
            return None
    if dated or stamp.time() == time.min:
        return stamp, _DAY
    fraction = _EXPLICIT_FRACTION.search(text)
    resolution = len(fraction[1]) if fraction else 0
    return stamp, timedelta(microseconds=10 ** (6 - resolution))


def _display_cell(values, kinds, row, column, headings):
    present = (row, column) in kinds
    return {"column": column, "heading": headings[column - 1], "present": present,
            "value": values[column - 1] if present else None}


def _scan(records, physical, kinds, col, declared_times, position, account, currency, anchor_clock, anchor_amount):
    def raw(number, role, scalar=False):
        i = col[role]
        values = physical[number]
        allowed = {"text", "number"} if scalar else {"text"}
        return values[i - 1] if i <= len(values) and kinds.get((number, i)) in allowed else ""

    withheld_clocks = {}

    def clock(number):
        date = col.get("date")
        values = physical[number]
        candidates = table_import._row_time_declaration(values, declared_times)
        if candidates is not declared_times:
            withheld_clocks[number] = [item["index"] + 1 for item in candidates["time_role_declaration"]]
            reported_date = raw(number, "date") if date else ""
            if reported_date and table_import._date_only(reported_date) and (day := table_import._time(reported_date)):
                return day, timedelta(days=1), False
            return None
        if date and len(values) >= date and values[date - 1] and not raw(number, "date"):
            return None
        when = _wall_clock(raw(number, "clock"), raw(number, "date") if date else None)
        return (*when, True) if when else None

    anchor = clock(position)
    if anchor is None or not anchor[2] or anchor[0] != anchor_clock:
        return None
    since, anchor_precision, _ = anchor
    anchor_side = table_import._enum(raw(position, "direction"))
    anchor_currency = raw(position, "currency").strip()
    original_amount, amount_issue = table_import._money(raw(position, "amount", scalar=True), {"factor": Decimal(1)})
    if (records[position][0] not in {"imported", "duplicate"} or raw(position, "owner").strip() != account
            or table_import._CURRENCY.get(anchor_currency, anchor_currency.upper()) != currency
            or anchor_side not in table_import._IN or original_amount != anchor_amount or amount_issue
            or original_amount is None or original_amount <= 0
            or table_import._enum(raw(position, "status")) in _FAILED_SOURCE_VALUES):
        return None

    selected = []
    pending = []
    equal_clock_rows = []
    outflows = {}
    matched = 0
    for number, (disposition, reason) in records.items():
        # Compound status text can be unresolved upstream. Exclude a row on
        # status only when its actual source cell explicitly states failure.
        if (disposition == "non_transaction" and reason in {"blank_record", "feedback_only"}
                or table_import._enum(raw(number, "status")) in _FAILED_SOURCE_VALUES):
            continue
        owner = raw(number, "owner").strip()
        code = raw(number, "currency").strip()
        reported_currency = table_import._CURRENCY.get(code, code.upper())
        known_owner = bool(_BOOK.fullmatch(owner) and owner.strip("0"))
        known_currency = reported_currency in table_import._ISO_CURRENCIES
        if known_owner and owner != account or known_currency and reported_currency != currency:
            continue
        match = owner == account and reported_currency == currency
        matched += int(match)
        amount, issue = table_import._money(raw(number, "amount", scalar=True), {"factor": Decimal(1)})
        if amount is not None and amount <= 0:
            # This question is about positive recorded outflows. Non-positive
            # entries remain available in their original rows and journals.
            continue
        side = table_import._enum(raw(number, "direction"))
        when = clock(number)
        if side in table_import._IN and match and disposition in {"imported", "duplicate"}:
            if number != position and when == anchor:
                equal_clock_rows.append(number)
            continue
        # One reported second stays an equal clock; a whole day (a date or an
        # unproved midnight) is not one: a record of that day may follow the anchor.
        if when and (when[0] + when[1] <= since or when == anchor and when[1] < _DAY):
            if number != position and when == anchor and match:
                equal_clock_rows.append(number)
            continue
        outflow = (match and when and when[2] and side in table_import._OUT
                   and disposition in {"imported", "duplicate"} and not issue and amount is not None)
        if outflow:
            outflows[number] = when
        if outflow and when[0] >= since + anchor_precision:
            selected.append((when[0], when[1], number, amount))
        else:
            pending.append((number, when[0] if when else None))
    selected.sort()
    barriers = []
    target, precision = None, None
    if selected:
        at, precision, target, amount = selected[0]
        early = [n for n, start in pending if start is None or start < at + precision]
        tied = [n for start, _, n, _ in selected[1:] if start < at + precision]
        if early or tied:
            barriers = sorted({target, *early, *tied})
    else:
        early, tied = [n for n, _ in pending], []
        barriers = sorted(set(early))
    # A proved outflow left unordered only because it, the anchor, or the first
    # outflow it ties with spans a day: its order inside that day is unknown.
    # Any other barrier keeps its own reason.
    day_bound = {n for n in early if n in outflows and _DAY in (outflows[n][1], anchor_precision)}
    day_bound |= {n for n in tied if _DAY in (outflows[n][1], precision)}
    days = {"only": bool(day_bound) and all(n in day_bound for n in barriers if n != target),
            "rows": sorted(n for n in day_bound | ({target} if day_bound and target else set()) if outflows[n][1] == _DAY),
            "anchor": anchor_precision == _DAY and any(n in day_bound for n in early)}
    notes = [{"source_row": n, "clock_column": col["clock"], "note_columns": withheld_clocks[n]} for n in barriers
             if n in withheld_clocks][:_MAX_QUOTED_ROWS]
    return ((selected[0] if selected and not barriers else None), barriers, matched, sorted(equal_clock_rows), notes,
            days)


def read(case_id, own, locator, rows, *, workbook):
    """Return the ordinary card's native result or the original evidence gap."""
    from . import trace_review

    position = locator["source_row"]
    account = own.get("raw_self_account") or ""
    currency = own.get("currency")
    stamp = transaction_time.clock(own)
    if (not _BOOK.fullmatch(account) or not account.strip("0") or stamp is None
            or own.get("self_account") != own.get("payee_account")
            or currency not in table_import._ISO_CURRENCIES or locator["header_scope"] != "1"):
        return {}
    document, evidence = trace_review._original_layout(case_id, locator)
    last = document.get("source_rows")
    split_clock = workbook and table_import.is_bank_feedback39(document.get("columns", ()))
    uniform_workbook = workbook and not split_clock
    if split_clock:
        schema, expected = _BANK_SPLIT_CLOCK, table_import.BANK_FEEDBACK_39_COLUMNS
    else:
        schema = _BANK_UNIFORM
        expected = table_import.UNIFORM_FEEDBACK_35_COLUMNS if uniform_workbook else table_import.UNIFORM_FEEDBACK_37_COLUMNS
    columns = _roles(document, evidence, schema, expected, blank_tail=uniform_workbook)
    if columns is None or type(last) is not int or not 1 < position <= last <= _MAX_ROWS:
        return {}
    header = document["columns"]
    declared_times = {"trade_time": [{**item, "source_name": header[item["index"]]}
                                    for item in table_import._candidates(header, locator["parser_version"]).get("trade_time", ())]}
    note_columns = {index + 1 for item in declared_times["trade_time"] for index in item.get("time_note_indices", ())}
    if workbook:
        number = int(locator["member_path"].rsplit("/", 1)[1])
        if document.get("sheet") != locator["sheet"]:
            return {}

    scope = {"member_path": locator["member_path"], "first_row": 2, "last_row": last,
             "anchor_row": position, "clock_column": columns["clock"], "source_columns": sorted(columns.values()),
             "source_sha256": locator["sha256"], "member_sha256": locator["member_sha256"]}

    def pending(reason, positions=(), **details):
        return {"source_recorded_destination_pending": {**scope, "reason": reason,
                 "physical_source_rows": list(positions[:_MAX_QUOTED_ROWS]), "position_count": len(positions),
                 "full_coverage_verified": reason not in {"source_unavailable", "scope_incomplete"},
                 "financial_admission": False, **details}}

    bindings = db.q_raw("""select fs.source_id, r.member_path, r.source_row
        from flow_sources fs join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id
          and r.record_no=fs.source_row
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        where fs.case_id=? and fs.flow_id=? and r.disposition in ('imported','duplicate') limit 2""",
        [case_id, own["id"]])
    if bindings != [{"source_id": locator["source_id"], "member_path": locator["member_path"], "source_row": position}]:
        return pending("anchor_source_scope_ambiguous", [position])

    registered = db.q_raw("""select source_row,disposition,reason_code from import_records
        where case_id=? and source_id=? and member_path=? and source_row between 2 and ?""",
        [case_id, locator["source_id"], locator["member_path"], last])
    dispositions = {r["source_row"]: (r["disposition"], r["reason_code"]) for r in registered}
    if len(registered) != last - 1 or len(dispositions) != len(registered):
        return pending("scope_incomplete")
    try:
        original = imports._registered_original(case_id, locator["source_id"])
        if (original["active_batch_id"] is None or original["sha256"] != locator["sha256"]
                or original["size_bytes"] > _MAX_INPUT_BYTES):
            return pending("source_unavailable")
        with imports._source(original, snapshot=True) as stream:
            if workbook:
                source_columns = set(columns.values()) | note_columns
                if uniform_workbook:
                    source_columns.update((len(expected) + 1, len(expected) + 2))
                physical, kinds = import_originals._xlsx_rows(stream, number, locator["sheet"],
                    set(range(1, last + 1)), source_columns=source_columns, value_budget=_XLSX_VALUE_BUDGET)
            else:
                if locator["member_sha256"] != locator["sha256"]:
                    return pending("source_unavailable")
                with import_originals.csv_original_records(stream, locator["encoding"], document,
                                                          locator["parser_version"]) as records:
                    physical = dict(enumerate(records, 1))
                if len(physical) != last or any(len(row) != len(header) for row in physical.values()):
                    return pending("scope_incomplete")
                kinds = {(r, i): "text" for r, cells in physical.items() for i in columns.values() if i <= len(cells)}
    except ServiceError as error:
        if error.status not in {404, 409}:
            raise
        return pending("source_unavailable")
    except (OSError, ValueError, IndexError, KeyError, zipfile.BadZipFile, csv.Error, import_originals.ET.ParseError):
        return pending("source_unavailable")
    if set(physical) != set(range(1, last + 1)):
        return pending("scope_incomplete")
    if uniform_workbook:
        width = len(expected)
        # The import receipt can name two padding columns even when XLSX has
        # no header cells there. Neither padding column may contain a value.
        if (any(any(cells[width:]) for cells in physical.values())
                or any(kinds.get((1, i)) != "text" for i in range(1, width + 1))
                or [x.strip() for x in physical[1][:width]] != header[:width]):
            return pending("scope_incomplete")
    elif [x.strip() for x in physical[1]] != header:
        return pending("scope_incomplete")
    result = _scan(dispositions, physical, kinds, columns, declared_times, position, account, currency, stamp, Decimal(str(own["amount"])))
    if result is None:
        return pending("anchor_source_role_unproved", [position])
    found, barriers, count, same_clock, clock_notes, days = result
    scope.update(matching_rows=count, same_anchor_reported_clock_rows=same_clock[:_MAX_QUOTED_ROWS],
                 same_anchor_reported_clock_count=len(same_clock), financial_admission=False)
    if barriers:
        if clock_notes:
            scope["uncomparable_clock_originals"] = clock_notes
        return pending("time_of_day_order_unknown" if days["only"] else "clock_or_source_role_competition", barriers,
                       time_of_day_unknown_rows=days["rows"][:_MAX_QUOTED_ROWS],
                       anchor_time_of_day_unknown=days["anchor"])
    if found is None:
        return {"recorded_destination_absence": {**scope, "basis": "完整原表中同一明确本账、同币未见原报交易钟严格在后的正额出账。"}}
    clock, _, target, amount = found
    postings = {position: (stamp, "in"), target: (clock, "out")}
    bound = trace_review._bound_reported_rows(case_id, own, locator, postings, set(postings))
    if bound is None:
        return pending("observation_binding_unproved", [target])
    debit = bound[target]
    cells = physical[target]
    witness = lambda role: _display_cell(cells, kinds, target, columns[role], header)
    peer = witness("peer")
    if (debit["self_account"] != debit["payer_account"] or debit["amount"] != amount
            or not peer["present"] or kinds.get((target, columns["peer"])) != "text"
            or debit["raw_payee_account"] != (peer["value"] or "").strip()):
        return pending("outflow_fields_unproved", [target])
    source_cells = {name: witness(role) for name, role in (
        ("counterparty_name", "peer_name"), ("counterparty_card", "peer_card"),
        ("counterparty_source_context", "peer_context")) if role in columns}
    if uniform_workbook:
        card = source_cells["counterparty_card"]
        kind = kinds.get((target, columns["peer_card"]))
        if card["value"] and kind != "text":
            # A raw numeric cell does not carry its Excel display format
            # here. Keep the raw witness without asserting a card identifier.
            card.update(raw_value=card["value"], value=None, kind=kind, identifier_status="unverified")
    rows[debit["id"]] = {**db.clean(debit), "context_relation": "after"}
    return {"source_recorded_destination": {
        **scope, "anchor": {"id": str(own["id"]), "source_row": position},
        "debit": {"id": str(debit["id"]), "source_row": target, "amount": format(amount, ".2f"),
                  "currency": currency, "amount_column": columns["amount"], "currency_column": columns["currency"],
                  "clock": witness("clock"), "counterparty_account": peer,
                  "counterparty_source_role": "reported_account_or_card" if split_clock else "reported_account",
                  **source_cells,
                  "reported_status": witness("status"), "actual_success": "unconfirmed"},
        "basis": "逐行核对同一原表、本方原账号与原币种。已选出原报交易钟严格在后的首笔已记录正额出账。"
                 "同原报钟观察保留，实际发生顺序、交易成功与结算待核。",
    }}
