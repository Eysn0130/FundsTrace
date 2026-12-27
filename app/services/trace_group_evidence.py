"""Read-only evidence for a group of credits and debits in one accounting ledger."""
from datetime import time, timezone
from functools import lru_cache
from itertools import groupby
import json
import re
import unicodedata

from .. import db, event_resolution, ledger_navigation, principal_ledger, transaction_time


# Any heading that may speak of a zone, or name the one its times are in ("交易时间(UTC)"). One taken for a zone in error
# only leaves a step open; one missed orders the records wrongly, so a doubtful heading counts.
_ZONE_HEADING = re.compile(r"时区|時区|時區|时差|時差|偏移|世界[时時]|[夏冬](?:令[时時]|[时時]制)"
                           r"|[东東西]\s*(?:[一二三四五六七八九十]+|[0-9]{1,2})\s*[区區]"
                           r"|(?:标准|標準|当地|當地|本地|北京|香港|台北|澳门|首尔|悉尼|[美欧][东西]|太平洋|格林[威尼]治|纽约|东京|伦敦|新加坡)"
                           r"(?:交易)?[时時][间間]|[时時][间間]\W*(?:北京|香港|当地|本地)"
                           r"|utc|gmt|zone|(?:local|eastern|central|pacific|mountain|standard|daylight|beijing|hong\s*kong|singapore|china)"
                           r"[\s_/-]*(?:(?:transaction|txn|trade|date)[\s_/-]*)?(?:date|time)"
                           r"|offset(?!(?:ting)?[\s_-]*acc)|[+\u2212-](?:0?[0-9]|1[0-4]):[0-9]{2}|[+\u2212-][01][0-9]:?[0-9]{2}"
                           r"|[时時][间間]\W*[+\u2212-]\s*[0-9]|time\W*[+\u2212-]\s*[0-9]|[(\[【]\s*[+\u2212-]\s*[0-9]{1,4}(?:小时)?\s*[)\]】]"
                           r"|(?<![a-z])(?:tz|dst|cst|hkt|sgt|jst|kst|ist|msk|cet|cest|bst|est|edt|pst|pdt|et|ae[sd]t|ac[sd]t|aw[sd]t)(?![a-z])"
                           r"|txn?tz")


@lru_cache(4096)
def names_a_zone(heading):
    """Whether a heading may speak of a time zone, which no import reads into the times (`_ZONE_HEADING`)."""
    text = unicodedata.normalize("NFKC", str(heading)).casefold()
    # A bank may space or break a heading between its characters. Joined up it loses the word breaks and the sign,
    # and "out c…" or "input c…" would read as UTC.
    joined = re.sub(r"[op]utc(?=[a-z])", "", re.sub(r"[\s_-]+", "", text))
    return any(_ZONE_HEADING.search(form) for form in (text, joined))


def zoned_members(case_id):
    """The (source, member) of the case's imports with a heading that may speak of a time zone (`names_a_zone`);
    the member is None where the import kept one list of columns for the whole file."""
    found = set()
    for row in db.q_raw("""select import_id,columns_json,json_extract(result_json,'$.table_summary.documents') documents
            from import_sessions where case_id=?""", [case_id]):
        parts = [(doc["member_path"], doc.get("columns") or ()) for doc in json.loads(row["documents"] or "[]")] or [
            (None, json.loads(row["columns_json"] or "[]"))]
        found.update((row["import_id"], member) for member, columns in parts if any(map(names_a_zone, columns)))
    return found


def _positive_units(value):
    if value is None:
        return None
    try:
        result = principal_ledger.units(value)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return result if result > 0 else None


def _money(value):
    return None if value is None else principal_ledger.money(value)


def _direction(row, account, *, proved_direction=None):
    payer, payee = row.get("payer_account"), row.get("payee_account")
    if not account or row.get("self_account") != account or payer == payee:
        return None
    if payee == account and (payer or proved_direction == "in"):
        return "in"
    if payer == account and (payee or proved_direction == "out"):
        return "out"
    return None


def _clock_spans(case_id, rows):
    timed = [row for row in rows if row["trade_time"] is not None]
    dated = {int(row["id"]) for row in timed if row.get("day_only")}
    minutes = ledger_navigation._minutes(case_id, timed)
    return {row["id"]: ledger_navigation._clock_span(row, dated, minutes) for row in timed}


def _ordered(rows, metadata, spans):
    if any(row["trade_time"] is None for row in rows):
        return None
    ordered = []
    # A minute is an interval, not its first second. Intersecting
    # intervals need a common posting order, including at the boundaries.
    index = 0
    while index < len(rows):
        end = index + 1
        high = spans[rows[index]["id"]][1]
        while end < len(rows) and spans[rows[end]["id"]][0] <= high:
            high = max(high, spans[rows[end]["id"]][1])
            end += 1
        proven = principal_ledger.source_order(rows[index:end], metadata)
        if proven is None:
            return None
        latest = None
        for row in proven:
            low, high = spans[row["id"]]
            if latest is not None and high < latest:
                return None
            latest = max(latest, low) if latest is not None else low
        ordered.extend(proven)
        index = end
    return ordered


def _other_ledger_balances(case_id, rows):
    ids = list({row["id"] for row in rows})
    if not ids:
        return {}
    # Only already proved, effective opposite ledger observations may supply
    # another account's balance. Same-side observation balances never do.
    # Project the two sides once. Two independent effective_flows joins can
    # retain both complete identity maps even for a single selected event.
    peers = db.q_raw("""with pairs as materialized (
            select a.case_id, a.flow_id anchor_id, b.flow_id peer_id
            from event_members a join event_members b
              on b.case_id=a.case_id and b.event_id=a.event_id and b.status='confirmed'
            where a.case_id=? and a.status='confirmed' and a.flow_id in (select unnest(?::bigint[]))
              and b.flow_id<>a.flow_id
        ), book as materialized (
            select case_id,id,self_account,payer_account,payee_account,balance
            from effective_flows_among(?,(select list(anchor_id)||list(peer_id) from pairs))
        )
        select a.anchor_id::varchar anchor_id, p.id::varchar id, p.self_account, p.balance
        from pairs a join book f on f.case_id=a.case_id and f.id=a.anchor_id
        join book p on p.case_id=a.case_id and p.id=a.peer_id
        where p.self_account<>f.self_account and p.self_account in (f.payer_account,f.payee_account)
          and f.self_account in (f.payer_account,f.payee_account)
          and p.balance is not null order by a.anchor_id,p.id""", [case_id, ids, case_id])
    metadata = event_resolution.ledger_metadata(case_id, [int(row["id"]) for row in peers])
    grouped = {}
    for row in peers:
        grouped.setdefault(row["anchor_id"], []).append(row)
    return {key: {"flow_id": entry["id"], "account": entry["self_account"], "amount": str(entry["balance"]),
                  "book": metadata.get(entry["id"], {}).get("balance_kind") == "post_book"}
            for key, values in grouped.items() if len(values) == 1 for entry in values}


def _shared_wall_clock_source(case_id, account, currency):
    """(shared, read): a bare clock can order one ledger source, including all competing rows. Without one, the
    files may still write one clock, unless a heading of theirs speaks of a time zone, which nobody has read."""
    from ..source_ledger import settled_flows_sql
    books = db.q_raw(f"""with own_rows as (
        select f.id from {settled_flows_sql(case_id)} f
        left join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
        where f.case_id=? and (f.currency=? or upper(trim(coalesce(f.currency,''))) not in (select unnest(?::varchar[])))
          and (f.self_account=? or e.entity_id=?)
    )
    select s.source_id,r.member_path,
           count(distinct f.id)=(select count(*) from own_rows) complete
    from own_rows f
    join flow_sources s on s.case_id=? and s.flow_id=f.id
    join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
    join evidence_sources p on p.case_id=s.case_id and p.source_id=s.source_id and p.active
    where r.disposition in ('imported','duplicate')
    group by s.source_id,r.member_path""",
        [case_id, currency, list(principal_ledger.NAMED_CURRENCIES), account, account, case_id])
    members = {}
    for book in books:
        members.setdefault(book["source_id"], set()).add(book["member_path"])
    sessions = db.q_raw("""select import_id,columns_json,
               json_extract(result_json,'$.table_summary.documents') documents
        from import_sessions where case_id=? and import_id in (select unnest(?::varchar[]))""",
        [case_id, list(members)])
    for row in sessions:
        documents = json.loads(row["documents"] or "[]")
        if documents:
            headings = [heading for doc in documents if doc["member_path"] in members[row["import_id"]]
                        for heading in doc["columns"]]
        else:
            headings = json.loads(row["columns_json"] or "[]")
        if any(map(names_a_zone, headings)):
            return False, False
    return any(book["complete"] for book in books), len(sessions) == len(members)


def prepare(case_id, account, observations, *, strict_source_clock=False):
    stamps = [transaction_time.clock(row) for row in observations]
    currencies = {row.get("currency") or "" for row in observations}
    kinds = {transaction_time.basis(row) for row in observations}
    ids = [row["id"] for row in observations]
    side_balances = _other_ledger_balances(case_id, observations)
    result = {"status": "unknown", "reasons": [], "rows": [], "metadata": {},
              "side_balances": side_balances, "currency_gaps": []}
    if len(kinds) != 1 or None in stamps:
        return {**result, "reasons": ["mixed_or_missing_time"],
                "currency_gaps": principal_ledger.source_currency_gaps(case_id, account, ids)}
    start, end = min(stamps), max(stamps)
    if kinds == {"utc"}:
        # A timestamp stored at :00 may represent any instant within
        # the minute. Load both boundary minutes, then order and trim.
        start = start.replace(second=0, microsecond=0, tzinfo=timezone.utc)
        end = end.replace(second=59, microsecond=999999, tzinfo=timezone.utc)
    else:
        # A date-only record may have been materialized at midnight although
        # it belongs anywhere on that day. Read both boundary days in full.
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
        end = end.replace(hour=23, minute=59, second=59, microsecond=999999)
    result["currency_gaps"] = principal_ledger.source_currency_gaps(case_id, account, ids, start=start, end=end)
    if len(currencies) != 1 or principal_ledger.unknown_currency(next(iter(currencies))):
        return {**result, "reasons": ["currency_evidence_unknown"]}
    [currency] = currencies
    result.update(principal_ledger.read(case_id, account, currency, start, end))
    result["metadata"] = event_resolution.ledger_metadata(case_id, [int(row["id"]) for row in result["rows"]])
    result["spans"] = _clock_spans(case_id, result["rows"])
    result["told"] = {str(key) for key in ledger_navigation._told(case_id, account)}
    if strict_source_clock and kinds == {"unqualified"} and result["rows"]:
        shared, result["clocks_read"] = _shared_wall_clock_source(case_id, account, currency)
        if not shared:
            result["status"] = "unknown"
            result["reasons"] = [*result["reasons"], "source_clock_scope_unproved"]
    if result["rows"] and (result["status"] == "ready" or result["reasons"] == ["source_currency_unproved"]):
        result["competition"] = ledger_navigation.group_competition(case_id, account, observations)
    return result


def _own_balances(rows, metadata):
    if not rows:
        return None, None, False
    first, last = rows[0], rows[-1]
    book = lambda row: metadata.get(row["id"], {}).get("balance_kind") == "post_book"
    try:
        opening = principal_ledger.units(first["balance"]) if book(first) and first["balance"] is not None else None
        closing = principal_ledger.units(last["balance"]) if book(last) and last["balance"] is not None else None
        if opening is None or type(first["amount"]) is not int or not first.get("direction"):
            return None, closing, False
        opening -= first["amount"] if first["direction"] == "in" else -first["amount"]
        available = opening
        if opening < 0:
            return None, closing, False
        for row in rows:
            if type(row["amount"]) is not int or row.get("direction") not in {"in", "out"}:
                return opening, closing, False
            available += row["amount"] if row["direction"] == "in" else -row["amount"]
            if available < 0 or (book(row) and row["balance"] is not None
                                 and principal_ledger.units(row["balance"]) != available):
                return opening, closing, False
    except (TypeError, ValueError, ArithmeticError):
        return None, None, False
    return opening, closing, closing is not None and available == closing


def _competing(rows, selected, unproved):
    result = {"in": {"count": 0, "units": 0}, "out": {"count": 0, "units": 0}}
    unknown = 0
    for row in rows:
        if row["id"] in selected:
            continue
        direction, amount = row.get("direction"), row["amount"]
        if direction not in result or type(amount) is not int or row["id"] in unproved:
            unknown += 1
            continue
        result[direction]["count"] += 1
        result[direction]["units"] += amount
    return {key: {"count": entry["count"], "amount": _money(entry["units"])} for key, entry in result.items()}, unknown


def selected_order_upper_bound(postings, currency):
    """Capacity of the chosen postings if their reported clock orders availability.

    A midnight without an offset may be a dropped time of day (time_precision.of):
    it spans its day, so like an equal clock it does not order an opposite
    posting of that day.
    """
    def clock(row):
        return row["clock"]

    if any(credit["clock"].date() == debit["clock"].date() and time.min in (credit["clock"].time(), debit["clock"].time())
           for credit in postings if credit["direction"] == "in" for debit in postings if debit["direction"] == "out"):
        return None
    ordered = sorted(postings, key=clock)
    credits = [row for row in ordered if row["direction"] == "in"]
    total_credit = available = joint_upper = 0
    same_direction_ties = False
    targets = []
    for stamp, group in groupby(ordered, key=clock):
        bucket = list(group)
        side = bucket[0]["direction"]
        if any(row["direction"] != side for row in bucket):
            return None
        same_direction_ties |= len(bucket) > 1
        units = sum(row["units"] for row in bucket)
        if side == "in":
            total_credit += units
            available += units
            continue
        # The debit group draws once from the shared capacity. Each target's
        # separate upper bound is independent of any same-time display order.
        used = min(available, units)
        joint_upper += used
        available -= used
        later = sorted(credit["source_row"] for credit in credits if clock(credit) > stamp)
        for row in sorted(bucket, key=lambda row: row["source_row"]):
            targets.append({
                "ref": f"F{row['flow_id']}", "source_row": row["source_row"],
                "upper": _money(min(total_credit, row["units"])), "later_source_rows": later,
            })
    result = {"currency": currency, "joint_upper": _money(joint_upper), "targets": targets}
    if same_direction_ties:
        result["same_direction_ties"] = True
    return result


def _joint_share(rows, opening, sources, targets, *, maximize):
    """Extremize total group contribution in one reconciled recorded ledger."""
    tagged, other, total = 0, opening, 0
    for row in rows:
        amount, key = row["amount"], row["id"]
        if row["direction"] == "in":
            tagged += amount if key in sources else 0
            other += amount if key not in sources else 0
        else:
            # For the maximum, spend tagged money on a target and preserve it
            # at other debits; reversing these preferences attains the minimum.
            target = key in targets
            spend = min(amount, tagged) if target == maximize else max(0, amount - other)
            tagged -= spend
            other -= amount - spend
            if target:
                total += spend
    return total


def _allocation_summary(currency, opening, competitors, lower, upper, total):
    """Explain the attainable share of the group, never sum individual maxima."""
    if upper == 0:
        return "按账面先后和余额，这组入账没有流入所选出账。"
    if lower == total:
        return f"按账面先后和余额，出账 {currency} {_money(total)} 全部来自所选入账。"
    if lower == upper:
        return f"按账面先后和余额，出账中有 {currency} {_money(lower)} 来自所选入账。"
    parts = []
    if opening:
        parts.append(f"原有余额 {_money(opening)}")
    for kind, label in (("in", "另有入账"), ("out", "另有支出")):
        item = competitors[kind]
        if item["count"]:
            parts.append(f"{label} {item['count']} 笔合计 {item['amount']}")
    why = "，".join(parts)
    detail = f"（{why}）" if why else ""
    return f"按账面记录，出账中可来自所选入账的金额为 {currency} {_money(lower)}–{_money(upper)}{detail}。"


def evidence(account, incoming, outgoing, interval, *, retain_scope=False, proved_directions=None):
    selected = incoming + outgoing
    selected_ids = {str(row["id"]) for row in selected}
    proved_directions = proved_directions or {}
    checks = {"ledger_roles": all(_direction(row, account, proved_direction=proved_directions.get(row["id"])) == side
                                  for side, items in (("in", incoming), ("out", outgoing))
                                  for row in items)}
    currencies = {row.get("currency") or "" for row in selected}
    currency = next(iter(currencies)) if len(currencies) == 1 else ""
    unproved_ids = {row["id"] for row in interval["currency_gaps"]}
    unproved_selected = bool(selected_ids & unproved_ids)
    intake = [_positive_units(row["amount"]) for row in incoming]
    outtake = [_positive_units(row["amount"]) for row in outgoing]
    checks["currency_amount"] = (not unproved_selected and
        not principal_ledger.unknown_currency(currency) and None not in intake + outtake)
    times = [transaction_time.clock(row) for row in selected]
    comparable = None not in times and len({transaction_time.basis(row) for row in selected}) == 1
    start, end = (min(times), max(times)) if comparable else (None, None)
    time_basis = transaction_time.basis(selected[0]) if comparable else None
    end_date_unknown = comparable and time_basis == "unqualified" and end.time() == time.min
    recorded = interval.get("spans", {})
    if comparable and selected_ids <= recorded.keys():
        start = min(recorded[key][0] for key in selected_ids)
        end = max(recorded[key][1] for key in selected_ids)
    unproved_interval = comparable and any(
        row["stamp"] is None or row["basis"] != time_basis
        or row["stamp"] <= end and row.get("latest", row["stamp"]) >= start
        or (end_date_unknown and row["stamp"].date() == end.date())
        or (time_basis == "unqualified" and row["stamp"].date() == start.date()
            and row["stamp"].time() == time.min)
        for row in interval["currency_gaps"])
    uncertain_start = comparable and time_basis == "unqualified" and any(
        row["trade_time"] is not None and row["trade_time"].date() == start.date()
        and row["trade_time"] < start and row["trade_time"] == start.replace(hour=0, minute=0, second=0, microsecond=0)
        for row in interval["rows"])
    uncertain_end = end_date_unknown and any(
                         row["trade_time"] is not None and row["trade_time"].date() == end.date() and row["trade_time"] > end
                         for row in interval["rows"])
    rows = [row for row in interval["rows"] if comparable and (row["trade_time"] is None
            or recorded[row["id"]][0] <= end and recorded[row["id"]][1] >= start)]
    metadata = interval["metadata"]
    date_order_unknown = uncertain_start or uncertain_end or principal_ledger.has_day_only_order_conflict(rows)
    ordered = None if date_order_unknown else _ordered(rows, metadata, recorded)
    positions = {row["id"]: index for index, row in enumerate(ordered or [])}
    source_ids = [str(row["id"]) for row in incoming]
    target_ids = [str(row["id"]) for row in outgoing]
    located = selected_ids <= positions.keys()
    earliest_debit_has_credit = located and min(positions[key] for key in source_ids) < min(positions[key] for key in target_ids)
    last_credit_has_debit = located and max(positions[key] for key in source_ids) < max(positions[key] for key in target_ids)
    checks["order"] = bool(earliest_debit_has_credit and last_credit_has_debit)
    future_inputs = located and min(positions[key] for key in source_ids) >= max(positions[key] for key in target_ids)
    if located:
        rows = ordered[min(positions[key] for key in selected_ids):max(positions[key] for key in selected_ids) + 1]
    competitors, unknown = _competing(rows, selected_ids, unproved_ids) if rows else (None, 0)
    opening, closing, reconciled = _own_balances(rows if located else [], metadata)
    # prepare() reads a union of candidate intervals. This reason alone is
    # re-evaluated for the card's own narrower interval using the source gaps.
    ledger_ready = interval["status"] == "ready" or (
        interval["status"] == "unknown" and interval["reasons"] == ["source_currency_unproved"])
    # Balances that gave a record its way agree with it whatever the ledger lacks.
    told = interval.get("told", set()) & {row["id"] for row in rows}
    checks["own_balance"] = bool(reconciled and ledger_ready and not unproved_interval and not told)
    nearby = interval["side_balances"]
    opposite = {side: [nearby[key] for key in ids if key in nearby] for side, ids in
                (("before", source_ids), ("after", target_ids))}
    checks["adjacent_balances"] = all(len(opposite[side]) == len(ids) and all(item["book"] for item in opposite[side])
                                       for side, ids in (("before", source_ids), ("after", target_ids)))
    external = []
    unplaced = False
    if located and interval.get("competition"):
        spans, opposing, unplaced = interval["competition"]
        low = min(spans[key][0] for key in selected_ids)
        high = max(spans[key][1] for key in selected_ids)
        external = [key for key, first, last in opposing if first <= high and last >= low and key not in selected_ids]
    checks["interval_records"] = bool(located and ledger_ready and not unknown and not unproved_interval
                                      and not external and not unplaced)
    pattern = ("整进" if len(incoming) == 1 else "散进") + ("整出" if len(outgoing) == 1 else "散出")
    amounts = f"入账 {len(incoming)} 笔、出账 {len(outgoing)} 笔"
    if checks["currency_amount"]:
        amounts += f"（{currency} {_money(sum(intake))} → {_money(sum(outtake))}）"
    balance = (f"本方首笔前余额 {currency} {_money(opening)}，末笔后余额 {_money(closing)}"
               if checks["own_balance"] else "本方区间的账面余额衔接待核")
    time_note = "先后可回查" if checks["order"] else "先后或组内资金接续待核"
    competition = "区间其他收支待核"
    if competitors:
        prefix = "区间另记录" if checks["interval_records"] else "本次读取中另见"
        competition = (f"{prefix}入 {competitors['in']['count']} 笔（{competitors['in']['amount']}）、"
                       f"出 {competitors['out']['count']} 笔（{competitors['out']['amount']}）")
    peers = (f"前一侧账户可核账面余额 {sum(item['book'] for item in opposite['before'])}/{len(incoming)}，"
             f"后一侧 {sum(item['book'] for item in opposite['after'])}/{len(outgoing)}")
    reasons = [reason for reason in interval["reasons"] if reason != "source_currency_unproved"]
    if date_order_unknown:
        reasons.append("boundary_date_precision_unknown")
        time_note = "边界日有午夜记录，原始时刻待核"
    if future_inputs:
        reasons.append("selected_debits_precede_all_credits")
        time_note = "所选出账均早于所选入账，本组来源不能承接这些出账"
    if unproved_selected or unproved_interval:
        reasons.append("source_currency_unproved")
        competition += "，另有原件币种未明的记录"
    mixed_currency = (not unproved_selected and len(currencies) > 1
                      and all(not principal_ledger.unknown_currency(value) for value in currencies))
    if mixed_currency:
        amounts += "，所选币种不同，分别核对"
        reasons.append("mixed_currency")
    if external or unplaced:
        reasons.append("other_ledger_movement")
        competition += "，另有尚未和本方逐笔对应的跨账簿收支"
    joint = None
    if checks["ledger_roles"] and checks["own_balance"] and checks["currency_amount"] and checks["interval_records"]:
        sources, targets = set(source_ids), set(target_ids)
        lower = _joint_share(rows, opening, sources, targets, maximize=False)
        upper = _joint_share(rows, opening, sources, targets, maximize=True)
        joint = {"min": _money(lower), "max": _money(upper)}
    share = (f"按已记录账面条件，所选入账在整组选定出账中的可行份额为 {currency} {joint['min']}–{joint['max']}。"
             if joint is not None else "")
    if joint is None and checks["currency_amount"] and sum(intake) < sum(outtake):
        share = f"所选入账合计比出账少 {currency} {_money(sum(outtake) - sum(intake))}。"
    if mixed_currency:
        judgment = "两侧币种不同，需要分别核对资金来源和去向。"
    elif "source_clock_scope_unproved" in reasons:
        judgment = "原件的交易时钟口径未核，区间与资金先后待核。"
    elif future_inputs:
        judgment = "所选出账早于入账，这组记录无法支持该资金关联。"
    elif (external or unplaced) and checks["currency_amount"] and not unproved_interval:
        limit = _money(min(sum(intake), sum(outtake)))
        reason = "另有时刻未确定的收支" if unplaced else f"另一本账记录了期间的 {len(external)} 笔收支，尚未和本账逐笔对应"
        judgment = f"{reason}，按所选收支金额，最多可关联 {currency} {limit}。"
    elif joint is not None:
        judgment = _allocation_summary(currency, opening, competitors, lower, upper, sum(outtake))
        if beside := interval.get("open_rows_beside"):
            judgment += f"本账户另有 {beside} 条其他币种的来源记录待核，不影响本次 {currency} 金额。"
        if interval.get("open_rows_closed"):
            judgment += "另有来源记录待核，本账户区间前后余额逐笔衔接，区间内没有缺记。"
    elif not checks["currency_amount"] or unproved_interval:
        judgment = "区间内有金额或币种无法核定的记录，不能与本笔直接相加。"
    elif not checks["order"]:
        judgment = "入账和出账的先后没有排定，改变顺序会影响可用资金。"
    else:
        judgment = "本方余额与区间收支还未逐笔对上，当前只显示原始收支。"
    values = [str(row["id"]) for row in rows if row["id"] not in selected_ids]
    refs = list(dict.fromkeys([*external[:2], *(str(row["id"]) for row in rows[:1] + rows[-1:]), *values[:6],
                              *(item["flow_id"] for items in opposite.values() for item in items[:2])]))
    return {"score": None if future_inputs or mixed_currency else round(100 * sum(checks.values()) / len(checks)),
            "checks": checks, "pattern": pattern,
            "source_ids": source_ids, "target_ids": target_ids, "currency": currency,
            "observed_in": _money(sum(intake)) if checks["currency_amount"] else None,
            "observed_out": _money(sum(outtake)) if checks["currency_amount"] else None,
            "opening_balance": _money(opening) if checks["own_balance"] else None,
            "closing_balance": _money(closing) if checks["own_balance"] else None,
            "other_entries": competitors, "adjacent_balances": opposite,
            "conditional_group_share": joint, "open_rows_beside": interval.get("open_rows_beside", 0), "evidence_row_ids": refs, "other_evidence_limited": len(values) > 6,
            **({"_range_record_ids": [str(row["id"]) for row in rows]} if retain_scope and checks["interval_records"] else {}),
            "interval": {"start": transaction_time.text(start), "end": transaction_time.text(end),
                         "basis": time_basis},
            "reasons": reasons, "attribution_status": "unknown",
            "judgment": judgment,
            "basis": f"{pattern}，{amounts}。{time_note}，{balance}。{competition}，{peers}。{share}现实账期完整性和本金归属待核。"}
