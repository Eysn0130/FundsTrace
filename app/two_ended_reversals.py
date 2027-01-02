"""Numbered reversals in a table naming both ends (return-interval-v4).

The first pass still has the monetary facts of both rows. The second pass
retains them on the excluded records, never as invented ledger entries.
The same checks apply to a payment repeated in another statement.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal
from itertools import chain
import hashlib
import json
import re

from . import account_keys, balance_chain, counterparty, return_interval, table_amount_sign as sign, transaction_time


# The retained endpoint proof format is the same for both readings.
READING = "return-interval-v4"
RANGE_READING = "return-interval-v5"
POSITION_READING = "return-interval-v6"
PRINT = "_two_ended_print"
_SHORTENED = re.compile(r"[*＊×●○□?？某…#＃]|\.\.|[xXｘＸ]{3,}|[0-9][eE][+][0-9]+|[.][0-9]+[eE][0-9]+")
_SUB = {"子账号", "子帐号", "子账户", "子账户号", "子账户序号", "子户号", "分户号"}
_BOOK = {"own", "bank", "sub", "card", "post", "order", "event", "status", "clear"}
NO_BOOK = {"own": "", "bank": "", "sub": "", "card": "", "post": False,
           "order": "", "event": "", "status": "", "clear": True}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def whole(end):
    """Only a literal account. In particular a short identifier has no aliases here."""
    return (counterparty.given(end) and not account_keys.masked(end) and not _SHORTENED.search(end)
            and account_keys.partial_number(end) is None)


def claim(flow, *, current=True):
    """One complete citation, or a reversal bearing the same issued number."""
    from . import near_times
    cells = [text for text in (flow["summary"], flow["channel"]) if text]
    words = "；".join(cells)
    # An extracted prefix is not a citation. Test the remainder in that
    # very cell, including when the word 冲正 was in a different column.
    citations = [match for cell in cells for match in sign._LATER_ORIGINAL_NUMBER.finditer(cell)]
    if citations and (len(citations) != 1 or citations[0].string[citations[0].end():].strip("，,。；; ")):
        return None
    # The structure reader may no longer be active at commit or restore.
    # Reuse the complete registered token instead of re-reading a prefix.
    named = citations[0][1] if citations else ""
    if not current and named != sign.original_number(words):
        return None  # A prior source cannot gain a new reading of its number.
    plain = sign._LATER_ORIGINAL_NUMBER.sub("", words, count=1).strip("，,；; ") if named else words
    number = named or flow["trade_no"]
    if (not sign._serial(number) or sign.placeholder_number(number) or _SHORTENED.search(number) or account_keys.masked(number)
            or sign._ORIGINAL_NUMBER_HEADING.search(plain) or not near_times._plain(plain)
            or sign.charged(words) or sign.refund(words) or sign.repayment_only(words)):
        return None
    return number, named


def action_number(row, candidates):
    """An internal action code in an issued return number is not an outcome.

    Require the bank's explicit, independently cited reversal. A whole
    status, a failed action or an outcome in any other cell still speaks.
    """
    from . import table_import as source, table_status
    numbers = candidates.get("trade_no", ())
    if len(numbers) != 1 or numbers[0].get("source_name") != "交易流水号":
        return None
    number = source._text(source._value(row, numbers[0]))
    if ("CANCEL" not in number or not re.fullmatch(r"[A-Z0-9]+(?:[-_/][A-Z0-9]+)*[-_/]CANCEL(?:[-_/][A-Z0-9]+)+", number)
            or not sign._serial(number) or sign.placeholder_number(number)
            or table_status.told_failure("交易流水号", number.replace("CANCEL", ""))):
        return None
    words = source._sign_words(row, candidates)
    reference = claim({"trade_no": number, "summary": words, "channel": ""})
    if reference and reference[1] and sign.reversal(words):
        return numbers[0]["index"]
    return None


def book(flow, details, headings, cells, candidates, fact, header):
    """Supplement linked facts where an ordinary CSV has no archive declarations.

    A conflicted identity or an undecided status can block a match, even
    when its question is shown only on the first row of the table.
    """
    from . import event_resolution, identity_complement, table_import as source
    from .services.import_posting_overlap import _OWN_BANK_HEADINGS

    def values(field):
        return {text for item in candidates.get(field, ()) if (text := source._text(source._value(cells, item)).strip())}

    own = flow["self_account"] or ""
    banks = {source._text(cell).strip() for name, cell in zip(headings, cells)
             if name in _OWN_BANK_HEADINGS or name in ("账号开户银行", "交易账户开户银行")} - {""}
    subs = {source._text(cell).strip() for name, cell in zip(headings, cells) if name in _SUB} - {""}
    cards = values("self_card")
    if not (own or banks or subs or cards or candidates.get("self_account") or candidates.get("balance")
            or "跨账簿事件参考号" in headings or flow.get("trade_time_utc")):
        return
    status = values("status")
    meta = event_resolution.parse_fields(headings, [source._raw(cell) for cell in cells], accepted=True,
                                         posting_scope=header) if len(headings) == len(cells) else {}
    ledger = json.loads(meta.get(event_resolution.LEDGER_FIELD, "{}"))
    event = meta.get(event_resolution.DETAIL_FIELD)
    clear = (not fact.waits and all(len(group) <= 1 for group in (banks, subs, cards, status))
             and identity_complement.CONFLICT_FIELD not in details
             and not any(values(side + "_account") - {flow[side + "_account"]} for side in ("payer", "payee"))
             and not values("self_account") - {own})
    data = {"own": own, "bank": min(banks, default=""), "sub": min(subs, default=""),
            "card": min(cards, default=""), "post": ledger.get("balance_kind") == "post_book",
            "order": ledger.get("posting_order", ""), "event": _digest(event) if event else "",
            "status": min(status, default=""), "clear": clear}
    text = _json(data)
    # Missing evidence must never authorize exclusion by truncation.
    details[sign.ENDS_BOOK] = text if len(text.encode()) <= 1024 else "{}"
    if (clear and details[sign.ENDS_BOOK] == text and (sign._serial(flow["trade_no"]) or fact.reversal)
            and admitted(flow, details, fact.reversal)):
        flow[PRINT] = (text, fact.reversal)
    return_interval.observed()


def read_book(text):
    if text == "{}":
        return {"clear": False}
    data = json.loads(text)
    if (not isinstance(data, dict) or set(data) != _BOOK or _json(data) != text
            or any(type(v) is not (bool if k in ("clear", "post") else str) for k, v in data.items())
            or data["event"] and not re.fullmatch(r"[0-9a-f]{64}", data["event"])
            or data["order"] and not re.fullmatch(r"[1-9][0-9]{0,37}", data["order"])):
        raise ValueError("invalid two-ended book")
    return data


def previous_book(flow, details):
    """An earlier linked print can have all three explicit declarations.

    This never supplies a missing partner. It is compared with a current
    pair only, and only on a book whose registered facts are still complete.
    """
    from . import evidence_resolution, event_resolution
    names = evidence_resolution.validate_evidence(details[evidence_resolution.DETAIL_FIELD])
    ledger = event_resolution.validate_ledger(details[event_resolution.LEDGER_FIELD])
    owner = flow["self_account"]
    roles = names["endpoints"]
    if (not owner or names["own_side"] not in ("payer", "payee")
            or flow[names["own_side"] + "_account"] != owner
            or ledger["balance_kind"] != "post_book" or flow["balance"] is None
            or any(roles[side]["identifier_type"] != "account" or roles[side]["account"] != flow[side + "_account"]
                   for side in ("self", "payer", "payee"))):
        return None
    own = roles["self"]
    event = details.get(event_resolution.DETAIL_FIELD)
    return {**NO_BOOK, "own": owner, "bank": own["bank"], "card": own["card"], "post": True,
            "order": ledger["posting_order"], "event": _digest(event) if event else ""}


def precise(flow, details):
    from . import time_precision
    wall = flow["trade_time"]
    return (wall is not None and (flow.get("trade_time_utc") is not None or wall.time() != time.min)
            and time_precision.writes_seconds({"time_evidence": details.get("source_time_evidence"),
                                              "time_evidence_limited": details.get("source_time_evidence_limited")}, stamp=wall))


def printed_step(flow, details):
    """Closed limits for a possible balance step, never an exact endpoint."""
    from . import table_time_formats, time_precision
    stamp = flow.get("trade_time")
    if not stamp:
        return None
    if flow.get("trade_time_utc") is not None or stamp.time() != time.min:
        if (return_interval.version() < 6 or stamp.second or stamp.microsecond or precise(flow, details)
                or details.get("source_time_evidence_limited")
                or not table_time_formats.validate_source_time_evidence(details.get("source_time_evidence"))):
            return None
        minute = transaction_time.clock(flow)
        return minute, minute.replace(second=59, microsecond=999999)
    hour = time_precision.bounded_hour(stamp, {
        "time_evidence": details.get("source_time_evidence"),
        "time_evidence_limited": details.get("source_time_evidence_limited")})
    if hour is not None:
        return stamp.replace(hour=hour), stamp.replace(hour=hour, minute=59, second=59, microsecond=999999)
    return None


def admitted(flow, details, back, *, intermediate=False, local_day=False):
    from . import identity_complement, import_validation, table_contracts
    return (details.get("direction_basis") == "explicit_parties"
            and details.get("balance_basis") != table_contracts.BREAKPOINT_BASIS
            and (back or sign.SUSPECT_FIELD not in details)
            and not any(field in details for field in (sign.POSTING_FIELD, sign.QUESTION, sign.PARTY_FIELD, sign.BREAKPOINT,
                                                       identity_complement.CONFLICT_FIELD, "source_field_evidence_limited"))
            and (not flow["trade_no"] or {number.strip() for number in import_validation.stated_trade_numbers(details)}
                 == {flow["trade_no"]}) and (precise(flow, details) or local_day and not back
                                              or intermediate and not back and printed_step(flow, details) is not None))


def _step_range(row):
    stamp = transaction_time.clock(row)
    return row.get("step_range") or (stamp, stamp)


def overlaps(payment, back, step, limits=None):
    """Only discard an observation if every possible clock lies outside the run.

    A boundary tie can hide another posting. With mixed domains the full
    UTC-12 through UTC+14 civil envelope can disprove overlap, never prove
    an ordering. Use differences even at the calendar's representable ends.
    """
    first, last = payment["stamp"], back["stamp"]
    lo, hi = limits or _step_range(step)
    if not lo:
        return True
    zoned = step.get("trade_time_utc") is not None
    if not zoned and lo.time() == time.min and hi == lo:
        hi = lo.replace(hour=23, minute=59, second=59, microsecond=999999)
    if zoned == (payment.get("trade_time_utc") is not None):
        return hi >= first and lo <= last
    return first - hi <= timedelta(hours=14 if zoned else 12) and lo - last <= timedelta(hours=12 if zoned else 14)


def _ends(row):
    return row["payer_account"], row["payee_account"]


def separate_books(first, second):
    """Only named institutions or explicit subaccounts disqualify a rival.

    A different card by itself is not evidence of a different book.
    Neither a mask nor a blank can remove a possible original.
    """
    if not first or not second or not first.get("clear") or not second.get("clear"):
        return False
    for key in ("bank", "sub"):
        left, right = first[key], second[key]
        if left and right and not (_SHORTENED.search(left) or _SHORTENED.search(right)) and left != right:
            return True
    left, right = first["card"], second["card"]
    a, b = sign.subaccount(left), sign.subaccount(right)
    return bool(a and b and a != b and whole(left) and whole(right) and left[:-len(a)] == right[:-len(b)])


def compatible(payment, back, steps, *, local=False):
    """Number, endpoints, book, clock and (when declared) each post-book balance must agree."""
    from .principal_ledger import KNOWN_CURRENCIES
    # At package admission the two rows can be validated in isolation.
    # Rebuild always supplies the actual intervening entries, even if empty.
    check_run = steps is not None
    steps = steps or ()
    own = payment["self_account"]
    ends = _ends(payment)
    first, last = transaction_time.clock(payment), transaction_time.clock(back)
    stated = claim(back)
    if (not stated or stated[0] != payment["trade_no"] or not all(map(whole, ends))
            or ends[0] == ends[1] or ends[::-1] != _ends(back)
            or own != back["self_account"] or own and own not in ends
            or payment["amount"] != back["amount"] or payment["amount"] <= 0
            or payment["currency"] not in KNOWN_CURRENCIES or payment["currency"] != back["currency"]
            or transaction_time.basis(payment) != transaction_time.basis(back)
            or not first or not last or first >= last or len(steps) > sign.RUN_ROWS
            or not stated[1] and (last.date() - first.date()).days > 1):
        return False
    if any(sign.charge_of_reversal(payment[k]) or sign.reversal(payment[k]) for k in ("summary", "channel")):
        return False
    before, after = payment["book"], back["book"]
    if before.get("event") and before["event"] == after.get("event"):
        return False
    if local and before.get("order") and after.get("order") and int(before["order"]) >= int(after["order"]):
        return False
    for a, b in (("payer", "payee"), ("payee", "payer")):
        for field in ("name", "bank"):
            x, y = payment[a + "_" + field], back[b + "_" + field]
            if x and y and x != y:
                return False
    banks, cards, subs, names = set(), set(), set(), set()
    for item in (payment, back, *steps):
        book = item["book"]
        if (not book.get("clear", True) or book.get("own", own) != own or item["self_account"] != own
                or item["currency"] != payment["currency"] or transaction_time.basis(item) != transaction_time.basis(payment)):
            return False
        if book.get("bank"):
            banks.add(book["bank"])
        if book.get("sub"):
            if _SHORTENED.search(book["sub"]) or account_keys.masked(book["sub"]):
                return False
            subs.add(book["sub"])
        if book.get("card"):
            if not whole(book["card"]):
                return False
            cards.add(book["card"])
        if own:
            if _ends(item).count(own) != 1:
                return False
            side = "payer" if item["payer_account"] == own else "payee"
            banks.update(filter(None, (item[side + "_bank"],)))
            names.update(filter(None, (item.get("self_name"), item[side + "_name"])))
    if any(len(group) > 1 for group in (banks, cards, subs, names)):
        return False
    if check_run and own and before.get("post") and after.get("post") and None not in (payment["balance"], back["balance"]):
        value, previous = payment["balance"], first
        ordered = local and return_interval.version() >= 6
        order = before.get("order") if ordered else None
        for step in sorted(steps, key=_step_range):
            earliest, latest = _step_range(step)
            if not earliest:
                return False
            if latest < first or earliest > last:
                # The day's midnight marker entered the wider candidate search.
                # Its original hour can prove it outside the interval.
                continue
            if (not step["book"].get("post") or not previous < earliest <= latest < last
                    or value + balance_chain._moves(step)[0] != step["balance"]):
                return False
            if ordered and (position := step["book"].get("order")):
                if order and int(position) <= int(order):
                    return False
                order = position
            value, previous = step["balance"], latest
        if order and after.get("order") and int(order) >= int(after["order"]):
            return False
        if value - balance_chain._moves(payment)[0] != back["balance"]:
            return False
    return True


def _printed(row):
    from . import source_ledger
    return {key: (format(value, ".2f") if isinstance(value, Decimal) else transaction_time.text(value))
            for key in source_ledger.FLOW_FIELDS for value in [row.get(key)]}


def _clock_cells(text):
    # The first-pass monetary role is absent on the final excluded row.
    # The selected original clock cells must remain exactly the same.
    evidence = json.loads(text)
    return _digest([evidence["policy"], evidence["values"]])


def print_identity(*rows):
    """The complete canonical payment, including the owner outside the ordinary duplicate digest."""
    from . import table_import
    return tuple((table_import.flow_digest(row), row["self_account"] or "", row["self_name"] or "") for row in rows)


def _proof(member, payment, back):
    legs = [(row["position"], _printed(row), row["book"], row["reference"], row["identity"]) for row in (payment, back)]
    stamp = _digest([READING, member, legs, _clock_cells(payment["clock_cells"]), _clock_cells(back["clock_cells"])])
    values = [_json({"flow": flow, "book": context, "pair": stamp, "reference": reference})
              for _, flow, context, reference, _ in legs]
    return values if all(len(text.encode()) <= sign.POSTING_LIMIT for text in values) else None


def page_witnesses(facts, unavailable, bounds, plan):
    """One bare statement can establish which named debit came first (F69).

    There is no inferred time. The authorization consists of two physical
    positions, for this call only. It cannot support a cross-file fold.
    """
    from . import table_time_formats
    paths = {e.path for e in facts if e.reversal and not e.failed and not e.negative and
             not e.waits and (e.original_number or e.number)}
    if not paths:
        return {}
    days = {e.path for e in facts if e.path in paths and not e.reversal and e.time
            and ((e.path, e.row) in bounds or e.time.endswith(" 00:00:00"))}
    paths = {doc["member_path"] for doc in plan["documents"]
             if doc["member_path"] in days and len(doc["header_rows"]) == 1}
    if not paths:
        return {}
    by_document = defaultdict(list)
    for entry in facts:
        if entry.path in paths:
            by_document[entry.path].append(entry)
    relevant = {r["record_no"]: r for r in plan["records"] if r["member_path"] in paths}
    posted = {}
    for flow in plan["rows"]:
        record = relevant.get(flow["_source_row"])
        if not record:
            continue
        details, path = record["details"], record["member_path"]
        if flow["self_account"] or sign.ENDS_BOOK in details:
            paths.discard(path)
        posted[path, record["source_row"]] = flow, details
    approved = {}
    for path in paths:
        rows = by_document[path]
        numbers, returns = defaultdict(list), defaultdict(list)
        times = []
        for row in rows:
            if (row.failed or row.waits or row.zoned or row.negative or not row.time
                    or (path, row.row) not in posted):
                break
            # The interval flag is only present on some zero-second
            # spellings. Every printed clock can contradict page order.
            flow, details = posted[path, row.row]
            at = transaction_time.clock(flow)
            if return_interval.version() < 6:
                if row.interval_seconds and not row.time.endswith(" 00:00:00"):
                    times.append((row.time, row.time))
            elif span := printed_step(flow, details):
                times.append(span)
            elif at and at.time() != time.min:
                times.append((at, at))
            if row.reversal:
                returns[row.original_number or row.number].append(row)
            elif row.number:
                numbers[row.number].append(row)
        else:
            # Do not use the order of different sections, gaps in physical
            # evidence, a time-sorted export running backwards, or a lone
            # unqualified midnight as an ordering witness.
            ordered = (len(times) > 1 and times[0][1] < times[-1][0]
                       and all(a[1] <= b[0] for a, b in zip(times, times[1:]))
                       and all(a.row + 1 == b.row and a.time[:10] <= b.time[:10]
                               for a, b in zip(rows, rows[1:])))
            for number, backs in returns.items():
                if not number or len(backs) != 1 or len(numbers[number]) != 1 or (path, number) in unavailable:
                    continue
                original, back = numbers[number][0], backs[0]
                paid, evidence = posted[path, original.row]
                returned, reversal = posted[path, back.row]
                if (not admitted(paid, evidence, False, local_day=True) or not admitted(returned, reversal, True)
                        or not table_time_formats.validate_source_time_evidence(evidence.get("source_time_evidence"))
                        or not compatible(dict(paid, book=NO_BOOK), dict(returned, book=NO_BOOK), (), local=True)):
                    continue
                if not precise(paid, evidence):
                    before = transaction_time.clock(paid)
                    after = transaction_time.clock(returned)
                    span = printed_step(paid, evidence)
                    if span:
                        if span[1] >= after:
                            continue
                    elif (before.time() != time.min or before.date() == after.date()
                          and (not ordered or original.row >= back.row)):
                        continue
                # A different serial with a damaged clock cannot overrule
                # independent, exact evidence of this pair's order.
                approved[path, back.row] = original.row
    if approved:
        return_interval.observed()
    return approved


def _came_back(rows, paid, back):
    """Whether the printed balances of the own account prove that ``back`` returned ``paid``: after it the account holds
    what it held before the payment, less what every row between them moved. ``rows``: all the rows of that account."""
    first, last = (paid["trade_time"], paid["position"]), (back["trade_time"], back["position"])
    if None in (paid["balance"], back["balance"]) or first >= last:
        return False

    def moved(row):
        return -row["amount"] if row["payer_account"] == row["self_account"] else row["amount"]
    between = [row for row in rows if first < (row["trade_time"], row["position"]) < last]
    return all(row["clear"] for row in between) and paid["balance"] + sum(map(moved, between)) - moved(paid) == back["balance"]


def _only_payment_before(facts, unavailable, plan):
    """Pairs of a table of one's own account that bears no numbers: a minus that says 冲正 and copies the ends of the one
    payment of its amount between the two before it. Nothing else in the table may be what it takes back, and the
    balances must show that the money came back: without them another file may hold a better payment, and the same words
    may stand on money that went out once more. Both then count, and the reversal asks (rulings of 2027-01-02)."""
    found, by_place, by_amount = {}, {(e.path, e.row): e for e in facts}, defaultdict(list)
    for entry in facts:
        by_amount[entry.path, entry.currency, entry.amount].append(entry)
    for place, (_, partner) in ((sign.two_ended(facts, unavailable) or {}).get("direction") or {}).items():
        entry = by_place[place]
        if not entry.reversal or not entry.negative or entry.waits or entry.original_number or entry.number:
            continue
        alike = [e for e in by_amount[entry.path, entry.currency, entry.amount] if e is not entry]
        if [e.row for e in alike] == [partner] and not alike[0].failed and not alike[0].number and not alike[0].waits and (
                alike[0].ends == entry.ends and all(map(whole, entry.ends)) and alike[0].time <= entry.time
                and sign._apart(alike[0], entry) <= sign.ADJACENT_DAYS):
            found[place] = partner
    if not found:
        return found
    paths, numbers, books, rows = {path for path, _ in found}, {}, defaultdict(list), {}
    for record in plan["records"]:
        if record["member_path"] in paths:
            numbers[record["record_no"]] = record["member_path"], record["source_row"]
    for flow in plan["rows"]:
        if (place := numbers.get(flow["_source_row"])) and flow["self_account"] and flow["trade_time"]:
            row = rows[place] = {**flow, "position": place[1], "clear": (entry := by_place.get(place)) is not None and not entry.waits
                                 and not entry.failed and not entry.reversal and not entry.negative}
            books[place[0], flow["self_account"], flow["currency"]].append(row)
    return {(path, at): partner for (path, at), partner in found.items()
            if (back := rows.get((path, at))) and (paid := rows.get((path, partner))) and paid["self_account"] == back["self_account"]
            and _came_back(books[path, back["self_account"], back["currency"]], paid, back)}


def resolve(facts, unavailable, plan, *, page_pairs=None):
    """Check all plausible originals before making any exclusion.

    The anonymous payer/payee layout without book evidence keeps its F69
    convention for copied ends, minus signs and unnumbered rows. It cannot
    confer permission to remove a separately supported posting by likeness.
    """
    positions = {(e.path, e.row): e for e in facts}
    paths = {e.path for e in facts if e.reversal}
    records = {r["record_no"]: r for r in plan["records"] if r["member_path"] in paths}
    scoped = {r["member_path"] for r in records.values() if sign.ENDS_BOOK in r["details"]}
    result = sign.two_ended([e for e in facts if e.path not in scoped], unavailable) or {"direction": {}, "marks": {}}
    unnumbered = _only_payment_before([e for e in facts if e.path in scoped], unavailable, plan)
    # In a bare table F69 also has local-only rules (a copied flag, a
    # minus, a nearest payment, a sole open state or a date). Only the
    # affirmative, numbered reciprocal case can supply a portable proof.
    numbered = set()
    for place, (_, partner) in list(result["direction"].items()):
        entry = positions[place]
        original = positions[entry.path, partner]
        if (page_pairs and page_pairs.get(place) == partner
                and original.time.endswith(" 00:00:00") and not original.zoned):
            # The original in this table supplies the local order. Keep
            # its reciprocal journal marks, without a portable clock proof.
            continue
        if (entry.reversal and not entry.negative and not original.waits and not entry.waits
                and entry.ends == original.ends[::-1]
                and (entry.original_number or entry.number == original.number and sign._serial(entry.number))):
            numbered.add(place)
            for at in (place, (entry.path, partner)):
                del result["direction"][at]
                del result["marks"][at]
    if not scoped and not numbered:
        if any(e.reversal and e.original_number for e in facts):
            return_interval.observed()
        return result
    return_interval.observed()
    members = {m["member_path"]: m["sha256"] for m in plan["members"]}
    from . import event_resolution, evidence_resolution
    indexed, supports, references = {}, defaultdict(list), defaultdict(set)
    bounded = return_interval.version() >= 5
    by_position = return_interval.version() >= 6
    for flow in plan["rows"]:
        record = records.get(flow["_source_row"])
        if record is None:
            continue
        place = record["member_path"], record["source_row"]
        details = record["details"]
        entry = positions.get(place)
        book_info = read_book(details[sign.ENDS_BOOK]) if sign.ENDS_BOOK in details else NO_BOOK
        reference = details.get(event_resolution.DETAIL_FIELD)
        if reference and event_resolution._names_event(reference):
            references[reference].add(place)
        row = {**flow, "book": book_info, "position": place[1], "stamp": transaction_time.clock(flow),
               "reference": reference, "identity": details.get(evidence_resolution.DETAIL_FIELD) if reference else None,
               "clock_cells": details.get("source_time_evidence"),
               "clear": bool(entry and not entry.waits and not entry.failed and admitted(flow, details, entry.reversal))}
        if (bounded and entry and not entry.waits and not entry.failed
                and not entry.reversal and not row["clear"] and admitted(flow, details, False, intermediate=True)):
            row["step_range"] = printed_step(flow, details)
        indexed[place] = row
        if flow["self_account"]:
            zoned = bounded and flow.get("trade_time_utc") is not None
            supports[place[0], flow["self_account"], flow["currency"], zoned].append((row["stamp"], place[1]))

    # A missing end is a possible rival, never a candidate. The amount,
    # currency and serial narrow the set before any party or clock checks.
    by_number, returns, gaps = defaultdict(list), defaultdict(list), defaultdict(list)
    if unavailable:
        from . import import_validation
        for record in records.values():
            if record["disposition"] != "unresolved" and record["reason_code"] != "failed_transaction":
                continue
            details = record["details"]
            basis = json.loads(details.get(balance_chain.PENDING_FIELD, "{}"))
            for number in import_validation.stated_trade_numbers(details):
                gaps[record["member_path"], number.strip()].append(basis)
    for entry in facts:
        place = entry.path, entry.row
        if entry.reversal:
            if not entry.failed and (entry.path in scoped or place in numbered):
                result["marks"][place] = {"role": "reversal", "note": sign.UNMATCHED_NOTE,
                                          "suspect": (None, "原交易未定")}
            number = entry.original_number or entry.number
            returns[entry.path, entry.currency, entry.amount, number].append(entry)
        else:
            by_number[entry.path, entry.currency, entry.amount, entry.number].append(entry)
    for run in supports.values():
        run.sort()

    for key, claims in returns.items():
        path, currency, amount, number = key
        if not number:
            continue
        if (path, number) in unavailable and any(
                (not gap.get("currency") or gap["currency"] == currency)
                and (not gap.get("amount") or Decimal(gap["amount"]) in (0, Decimal(amount)))
                for gap in gaps.get((path, number), ({},))):
            continue
        for entry in claims:
            if path not in scoped and (path, entry.row) not in numbered:
                continue
            back = indexed.get((path, entry.row))
            if not back or not back["clear"] or not (stated := claim(back)) or stated[0] != number:
                continue
            parties = set(entry.ends)

            def possible(other):
                row = indexed.get((other.path, other.row))
                return (all(end in parties or not whole(end) for end in other.ends)
                        and not (row and separate_books(back["book"], row["book"])))

            if any(other is not entry and possible(other) for other in claims):
                continue
            originals = []
            for other in by_number[key]:
                if not possible(other):
                    continue
                paid = indexed.get((path, other.row))
                if (paid and paid["clear"] and transaction_time.basis(paid) == transaction_time.basis(back)
                        and paid["stamp"] > back["stamp"]):
                    continue  # A true retry after this return.
                originals.append(paid)
                if len(originals) > 1:
                    break
            if len(originals) != 1 or not (payment := originals[0]) or not payment["clear"]:
                continue
            if any(len(references.get(row["reference"], ())) > 1 for row in (payment, back)):
                # The event reader must see all independently attested
                # observations before an exclusion can be considered.
                continue
            steps = []
            if (payment["self_account"] and payment["book"].get("post") and back["book"].get("post")
                    and None not in (payment["balance"], back["balance"])):
                zoned = bounded and payment.get("trade_time_utc") is not None
                run = supports[path, payment["self_account"], currency, zoned]
                if bounded and (other := supports.get((path, payment["self_account"], currency, not zoned))):
                    # Adjacent dates narrow the search. Check the whole
                    # possible interval and book before refusing a pair.
                    start, end = payment["stamp"].toordinal() - 1, back["stamp"].toordinal() + 1
                    i = bisect_left(other, start, key=lambda entry: entry[0].toordinal())
                    j = bisect_right(other, end, lo=i, key=lambda entry: entry[0].toordinal())
                    if not by_position and i != j or any(
                            not separate_books(payment["book"], step["book"]) and overlaps(payment, back, step)
                            for k in range(i, j) for step in (indexed[path, other[k][1]],)):
                        continue
                lower = payment["stamp"]
                left = bisect_left(run, (lower.replace(second=0, microsecond=0) if by_position else lower,))
                right = bisect_right(run, (back["stamp"], float("inf")))
                # All imprecise wall readings are stored at midnight. Include
                # that bucket even when the debit is later in the day.
                start = end = 0
                if bounded and not zoned:
                    day = datetime.combine(payment["stamp"].date(), time.min)
                    start = bisect_left(run, (day,))
                    end = bisect_right(run, (day, float("inf")), hi=left)
                steps = []
                for k in chain(range(start, end), range(left, right)):
                    n = run[k][1]
                    if n in (payment["position"], back["position"]):
                        continue
                    step = indexed[path, n]
                    if by_position and (separate_books(payment["book"], step["book"]) or not overlaps(payment, back, step)):
                        continue
                    steps.append(step)
                    if len(steps) > sign.RUN_ROWS:
                        break
                if len(steps) > sign.RUN_ROWS or any(not (step["clear"] or step.get("step_range"))
                       or positions[path, step["position"]].reversal for step in steps):
                    continue
            if not compatible(payment, back, steps, local=True):
                continue
            if not (proof := _proof(members[path], payment, back)):
                continue
            for (one, other, role), text in zip(((payment, back, "reversed"), (back, payment, "reversal")), proof):
                place = path, one["position"]
                result["direction"][place] = ("pair", other["position"])
                result["marks"][place] = {"role": role, "endpoints": text}
                if one["identity"]:
                    result["marks"][place]["identity"] = one["identity"]
    for (path, back), original in unnumbered.items():
        # Local to this table: no portable proof is written.
        for at, partner, role in ((back, original, "reversal"), (original, back, "reversed")):
            result["direction"][path, at] = ("pair", partner)
            result["marks"][path, at] = {"role": role}
    return result


def _decode(details, position):
    """Read one non-financial journal row. A cut or inconsistent proof is never usable."""
    from . import event_resolution, evidence_resolution, import_validation, source_ledger, table_time_formats

    text = details[sign.ENDS_FIELD]
    doc = json.loads(text)
    if (not isinstance(doc, dict) or set(doc) != {"flow", "book", "pair", "reference"} or _json(doc) != text
            or len(text.encode()) > sign.POSTING_LIMIT
            or not isinstance(doc["flow"], dict) or set(doc["flow"]) != set(source_ledger.FLOW_FIELDS)
            or not re.fullmatch("[0-9a-f]{64}", doc["pair"])):
        raise ValueError("invalid two-ended evidence")
    flow = dict(doc["flow"])
    book_info = read_book(_json(doc["book"]))
    reference, identity = doc["reference"], details.get(evidence_resolution.DETAIL_FIELD)
    if reference is not None:
        event_resolution.validate_reference(reference)
        if _digest(reference) != book_info.get("event"):
            raise ValueError("inconsistent two-ended reference")
    if identity is not None and (not reference or evidence_resolution.validate_evidence(identity)["role"] != "transaction"):
        raise ValueError("inconsistent two-ended roles")
    for key in ("trade_time", "trade_time_utc"):
        if flow[key] is not None:
            flow[key] = datetime.fromisoformat(flow[key])
    for key in ("amount", "balance"):
        if flow[key] is not None:
            if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,15})\.[0-9]{2}", flow[key]):
                raise ValueError("invalid two-ended money")
            flow[key] = Decimal(flow[key])
    import_validation._facts(flow)
    clock = details.get("source_time_evidence")
    if (_printed(flow) != doc["flow"] or not book_info["clear"] or book_info["own"] != flow["self_account"]
            or not table_time_formats.validate_source_time_evidence(clock) or not precise(flow, details)
            or not isinstance(flow["trade_no"], str)
            or flow["trade_no"] and {n.strip() for n in import_validation.stated_trade_numbers(details)} != {flow["trade_no"]}
            or "source_field_evidence_limited" in details or sign.POSTING_FIELD in details
            or sign.ENDS_BOOK in details or sign.SUSPECT_FIELD in details
            or details.get("financial_effect") != "not_a_flow" or details.get("source_row") != str(position)):
        raise ValueError("inconsistent two-ended source")
    if flow["trade_time_utc"] and not any(x["raw"] == flow["trade_time_original"] and x["role"] != "posting"
                                          for x in json.loads(clock)["values"]):
        raise ValueError("inconsistent two-ended instant")
    if raw := details.get(balance_chain.PENDING_FIELD):
        facts = json.loads(raw)
        if (facts.get("account") and facts["account"] != balance_chain.account_key(flow["self_account"])
                or facts.get("currency") and facts["currency"] != flow["currency"]
                or any(facts.get(k) is not None and Decimal(facts[k]) != flow[k] for k in ("amount", "balance"))):
            raise ValueError("inconsistent two-ended balances")
    return dict(flow, book=book_info, position=position, stamp=transaction_time.clock(flow), clock_cells=clock,
                reference=reference, identity=identity)


class Pairs:
    """Read both directions of the physical link, also after member paths and record numbers were remapped."""

    def __init__(self):
        self.pending = {}

    def add(self, source, path, member, position, number, disposition, reason, details, *, link=None):
        role = details.get(sign.ROLE_FIELD)
        other = details.get(sign.PAIR_ROW_FIELD)
        if (role not in ("reversal", "reversed") or not re.fullmatch("[1-9][0-9]{0,17}", other)
                or position == int(other) or disposition != "non_transaction" or reason != sign.PAIRED):
            raise ValueError("invalid two-ended location")
        row = _decode(details, position)
        row.update(source_id=source, member_path=path, member_sha256=member, record_no=number,
                   id=link, partner=int(other), role=role,
                   proof=details[sign.ENDS_FIELD])
        mate = self.pending.pop((source, path, int(other)), None)
        if mate is None:
            self.pending[source, path, position] = row
            return None
        paid, back = (row, mate) if role == "reversed" else (mate, row)
        if (mate["partner"] != position or mate["role"] == role
                or _proof(member, paid, back) != [paid["proof"], back["proof"]]
                or not compatible(paid, back, None, local=True)):
            raise ValueError("two-ended pair disagrees")
        return paid, back

    def finish(self):
        if self.pending:
            raise ValueError("incomplete two-ended pair")


def event_profile(readings, profile):
    from . import table_import
    return (profile == table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE
            and readings.get("table_decoding") == table_import.VOUCHER_REFERENCE_PROFILE)


def registered(readings, profile):
    return (readings.get(return_interval.RECEIPT_KEY) in (READING, RANGE_READING, POSITION_READING)
            and readings.get(sign.RECEIPT_KEY) in {"amount-sign-reading-v31", "amount-sign-reading-v32", "amount-sign-reading-v33", "amount-sign-reading-v34", "amount-sign-reading-v35"}
            and (readings.get("table_structure") in ("table-structure-reading-v33", "table-structure-reading-v34",
                                                     "table-structure-reading-v35", "table-structure-reading-v36",
                                                     "table-structure-reading-v37", "table-structure-reading-v38", "table-structure-reading-v39")
                 or event_profile(readings, profile)))


def saved_pairs(case_id, source_id=None):
    """The active complete pairs. During commit check just the newly written journal."""
    from . import db, table_import
    from .table_cancellation_links import active_support_sql
    pairs = Pairs()
    clause = "r.source_id=?" if source_id is not None else active_support_sql("p")
    with db.raw_rows(f"""select r.source_id,r.record_no,r.member_path,r.source_row,r.record_key,
                r.disposition,r.reason_code,r.details_json,m.sha256,p.readings_json,p.parser_version,s.flow_id
            from import_records r join import_sources p using(case_id,source_id)
            join import_members m using(case_id,source_id,member_path)
            left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            where r.case_id=? and {clause} and m.role='table' and contains(r.details_json,'"{sign.ENDS_FIELD}"')
            order by r.source_id,r.record_no""", [case_id, source_id] if source_id is not None else [case_id]) as records:
        for r in records:
            path, member, position = r["member_path"], r["sha256"], r["source_row"]
            if (not registered(json.loads(r["readings_json"] or "{}"), r["parser_version"])
                    or table_import.record_key(path, member, position) != r["record_key"]):
                raise ValueError("unregistered two-ended original")
            if found := pairs.add(r["source_id"], path, member, position, r["record_no"], r["disposition"],
                                  r["reason_code"], json.loads(r["details_json"]), link=r["flow_id"]):
                yield found
    pairs.finish()


def repeated_links(case_id, rows):
    """A row exposed by a late rival may itself be printed again.

    The original's non-transaction disposition cannot be a regular
    duplicate key. Require its verified pair, matching book and exact
    observation on both sides, once per upload. The normal posting-link
    verifier still checks the stored money and active support at use.
    """
    from . import db
    if not db.q_raw(f"""select 1 from case_reversals x join import_records r using(case_id,source_id,record_no)
            where x.case_id=? and x.flow_id is not null and r.reason_code='{sign.PAIRED}'
              and contains(r.details_json,'"{sign.ENDS_FIELD}"') limit 1""", [case_id]):
        return {}
    issued = defaultdict(set)
    for pair in saved_pairs(case_id):
        for leg in pair:
            if leg["id"] is not None:
                issued[print_identity(leg), _json(leg["book"]), leg["role"] == "reversal"].add(leg["id"])
    repeated = defaultdict(list)
    for row in rows:
        if (mark := row.get(PRINT)) and (ids := issued.get((print_identity(row), *mark))) and len(ids) == 1:
            repeated[next(iter(ids))].append(row["_source_row"])
    return {positions[0]: fid for fid, positions in repeated.items() if len(positions) == 1}


def retry(paid, back, later, book):
    """A new payment shown after the full pair in the same physical statement."""
    original = paid["book"]
    prior = back["book"]
    return (all(later[k] == paid[k] for k in ("payer_account", "payee_account", "payer_bank", "payee_bank",
                                             "self_account", "trade_no", "currency", "amount"))
            and all(book[k] == original[k] for k in ("own", "card", "bank", "sub"))
            and transaction_time.basis(later) == transaction_time.basis(back)
            and transaction_time.clock(later) > back["stamp"]
            and book["post"] and prior["post"] and back["balance"] is not None
            and back["balance"] + balance_chain._moves(later)[0] == later["balance"]
            and (not book["order"] or not prior["order"] or int(book["order"]) > int(prior["order"]))
            and (not original["event"] or original["event"] != book["event"]))
