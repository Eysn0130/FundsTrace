"""Compare posting clocks across separately registered bank exports.

This reads the complete active, pre-fold ledger. It proposes evidence to
same_side_pairs, which owns decisions, stable identities and publication.
Nothing here assigns an account, changes a clock or rewrites a journal.
"""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import time, timedelta
from itertools import groupby
import json
import re

from . import account_identity, db, native
from .services import import_posting_overlap as overlap

DAY = timedelta(days=1)
ISSUER_DIGITS = 8
NEAR = timedelta(minutes=15)
MICROSECOND = timedelta(microseconds=1)
_WALLET = ("支付宝·", "微信支付·", "支付机构·")
_SHEET = re.compile(r"(?:^|/)worksheets/[0-9]{4}$")


def _documents(case_id, *, single=False):
    # Sheets of one workbook are not independent files. Byte-for-byte
    # reuploads do not multiply the weight of an observation either.
    documents = {}
    members = []
    for row in db.q_raw("""select m.source_id,m.member_path,m.sha256,s.sha256 original,s.parser_version
            from import_members m join import_sources s using(case_id,source_id)
            semi join import_source_operations op on op.case_id=m.case_id and op.source_id=m.source_id and op.active
            where m.case_id=?""", [case_id]):
        if not overlap.same_side_kind(row["parser_version"]):
            continue
        path = row["member_path"]
        sheet = _SHEET.search(path)
        key = (row["original"], path[:sheet.start()]) if sheet else row["sha256"]
        members.append((row["source_id"], path, documents.setdefault(key, len(documents))))
    # The two lists of a single statement can raise a cross-owner
    # question. They never form two independent clock witnesses.
    return list(map(list, zip(*members))) if len(documents) >= (1 if single else 2) else None


def _placed(case_id, only=False):
    # Narrow file IDs are local to this comparison. Equality is based on
    # the original registrations, not a shortened hash or a filename.
    book = db.ledger_keys(case_id)
    own_filter = "and f.self_account in (select unnest(?::varchar[]))" if only else ""
    return f"""with documents as (
            select unnest(?::varchar[]) source_id,unnest(?::varchar[]) member_path,unnest(?::integer[]) doc),
        recorded as (
            select distinct l.flow_id, d.doc
              from flow_sources l
              join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
              join documents d on r.source_id=d.source_id and r.member_path=d.member_path
             where l.case_id=? and r.disposition in ('imported','duplicate')),
        placed as (
            select f.id, f.self_account own, trim(coalesce(f.self_name,'')) owner_name,
                   d.doc, f.currency, f.amount, f.balance,
                   coalesce(f.payer_account=f.self_account,false) paid, f.trade_time_utc is not null utc,
                   coalesce(f.trade_time_utc,f.trade_time) moment, trim(coalesce(f.trade_no,'')) serial,
                   coalesce(if(f.payer_account=f.self_account,f.payee_account,f.payer_account),'') peer,
                   trim(coalesce(if(f.payer_account=f.self_account,f.payee_name,f.payer_name),'')) named,
                   trim(coalesce(f.summary,'')) note
              from {book} f join recorded d on f.id=d.flow_id
             where f.case_id=? and coalesce(f.self_account,'')<>'' and f.amount>0
               and f.trade_time is not null and f.self_account in (f.payer_account,f.payee_account)
               and coalesce(f.payer_account,'')<>coalesce(f.payee_account,'') {own_filter})
        """


def _slots(case_id, documents, owners=None):
    """Keep whole overlapping windows. Include a same-time print that
    can disqualify a different-time match. The exact limit is applied later.
    """
    # Reach, moving balances, twins and returns all partition by owner.
    params = [*documents, case_id, case_id]
    if owners is not None:
        params.append(owners)
    sql = _placed(case_id, owners is not None) + """, close_rows as (
            select *, count(*) over book n, min(balance) over book low, max(balance) over book high
              from placed
              window book as (partition by own,doc,currency,utc),
                     reach as (partition by own,currency,paid,amount,utc order by moment
                               range between interval 1 day preceding and interval 1 day following)
              qualify min(doc) over reach <> max(doc) over reach and min(moment) over reach <> max(moment) over reach)
          select id,own,paid,currency,amount,utc,moment,serial,peer,named,note,balance,
                 list(doc) documents, bool_and(n=1 or coalesce(low<>high,false)) moving
            from close_rows group by all
           order by own,paid,currency,amount,utc,moment,id"""
    slots = []
    with db.raw_rows(sql, params) as stream:
        for _, entries in groupby(stream, lambda r: (r["own"], r["paid"], r["currency"], r["amount"], r["utc"])):
            slot = list(entries)
            if not slot[0]["currency"] or slot[0]["own"].startswith(_WALLET):
                continue
            for row in slot:
                row["documents"] = frozenset(row["documents"])
                row["serial"] = overlap.stated_trade_no({"trade_no": row["serial"]})
            slots.append(slot)
    return slots


def _serial_family(text, moment):
    """Running counters, a row's own timestamp and a short code are not
    independently issued references. Be conservative about long literals.
    """
    if not text or len(text) > 128 or not text.isascii():
        return
    pieces = re.findall(r"[0-9]+", text)
    digits = "".join(pieces)
    if len(digits.lstrip("0")) < ISSUER_DIGITS:
        return
    day = f"{moment.year:04}{moment.month:02}{moment.day:02}"
    stamp = day + f"{moment.hour:02}{moment.minute:02}{moment.second:02}"
    if digits.startswith(day):
        rest = digits[len(stamp) if digits.startswith(stamp) else len(day):]
        if len(rest.lstrip("0")) < 4:
            return
    fields = list(map(int, pieces))
    if fields[:3] == [moment.year, moment.month, moment.day] or fields in (
            [moment.hour, moment.minute], [moment.hour, moment.minute, moment.second]):
        return
    suffix = pieces[-1]
    return (text[:text.rfind(suffix)], len(suffix)), int(suffix)


def _issuer(rows):
    """A series with typical steps of at most ten is a counter.
    Judge it within one book in one document. Same instant fees need
    not disqualify an otherwise independent series.
    """
    seen = Counter()
    families = defaultdict(list)
    for serial, moment in rows:
        if item := _serial_family(serial, moment):
            family, number = item
            normalized = overlap._number_reading(serial)
            seen[normalized] += 1
            families[family].append((number, moment, normalized))
    usable = set()
    for family in families.values():
        family.sort()
        steps = sorted(b - a for (a, t, _), (b, u, _) in zip(family, family[1:]) if t != u)
        if len(steps) >= 2 and steps[len(steps) // 2] <= 10:
            continue
        usable.update(name for _, _, name in family if seen[name] == 1)
    return usable


def _context(case_id, documents, slots):
    """A file's other rows may contradict a match. Read those in the
    original book, including other amounts and opposite-side postings.
    """
    keys = {(r["own"], r["currency"], r["amount"], r["paid"], r["utc"])
            for slot in slots for r in slot[:1]}
    owners = sorted({k[0] for k in keys})
    numbered = {r["own"] for slot in slots for r in slot if r["serial"]}
    issued = {}
    returns = defaultdict(list)
    sql = _placed(case_id, True) + """
        select own,doc,moment,serial,paid,amount,currency,utc from placed order by own,doc,moment,id"""
    with db.raw_rows(sql, [*documents, case_id, case_id, owners]) as rows:
        for key, group in groupby(rows, lambda r: (r["own"], r["doc"])):
            serials = []
            for row in group:
                if row["serial"] and key[0] in numbered:
                    serials.append((row["serial"], row["moment"]))
                slot = (key[0], row["currency"], row["amount"], not row["paid"], row["utc"])
                if slot in keys:
                    returns[slot].append(row["moment"])
            if serials:
                issued[key] = _issuer(serials)
    for moments in returns.values():
        moments.sort()
    return issued, returns


def _dated_boundary(raw, limited, moment):
    """Require the retained transaction cells to actually write midnight.
    The comparison alone uses this fact. It cannot supply a precise clock
    to another reader, or infer a time from a date or a settlement field.
    """
    from . import table_time_formats
    if limited or not table_time_formats.validate_source_time_evidence(raw):
        return False
    evidence = json.loads(raw)
    role = evidence["ordinary_time_role"]
    if role not in ("transaction", "unspecified"):
        return False
    values = [v["raw"].strip() for v in evidence["values"] if v["role"] == role]
    day = f"{moment.year:04}{moment.month:02}{moment.day:02}"
    return bool(values) and all(value in (day + "000000", day + " 000000")
                                or re.search(r"(?:[ T日])0{1,2}[:：时]0{1,2}[:：分]0{1,2}(?:\.0+)?秒?$", value)
                                for value in values)


def _midnight(case_id, slots):
    candidates = {row["id"]: row for slot in slots for row in slot
                  if not row["utc"] and row["moment"].time() == time.min}
    if not candidates:
        return
    # Use all the active originals of the flow, so a date cannot borrow
    # seconds from a different print of that day.
    sql = """
        with wanted as materialized (
            select l.case_id,l.source_id,l.source_row,l.flow_id
              from flow_sources l
              semi join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
             where l.case_id=? and l.flow_id in (select unnest(?::bigint[])))
        select l.flow_id, json_extract_string(r.details_json,'$.source_time_evidence') evidence,
               json_exists(r.details_json,'$.source_time_evidence_limited') limited
          from import_records r join wanted l on l.case_id=r.case_id and l.source_id=r.source_id and r.record_no=l.source_row
         where r.case_id=? and r.disposition in ('imported','duplicate')"""
    with db.raw_rows(sql, [case_id, list(candidates), case_id]) as stream:
        for entry in stream:
            row = candidates[entry["flow_id"]]
            row["midnight"] = row.get("midnight", True) and _dated_boundary(
                entry["evidence"], entry["limited"], row["moment"])


def _party(left, right):
    """An explicit contradiction is stronger than a similar display name."""
    a, b = left["peer"], right["peer"]
    if ((a and b and a != b)
            or account_identity.names_apart((left["named"],), (right["named"],))):
        return "apart"
    if a and a == b:
        return "same"
    if not (a or b) and left["named"] and left["named"] == right["named"] and "*" not in left["named"]:
        return "same"
    return "unknown"


def _grade(left, right, issued, returns):
    """True is independent proof, False a question, None no viable pair."""
    duration = right["moment"] - left["moment"]
    if not timedelta(0) < duration < DAY:
        return
    fine = (left["moment"].replace(microsecond=0) == right["moment"].replace(microsecond=0)
            and left["moment"].microsecond == 0 and right["moment"].microsecond != 0)
    if not left["utc"] and (left["moment"].time() == time.min or right["moment"].time() == time.min):
        if left["moment"].date() == right["moment"].date() and not fine:
            return
        if not (left.get("midnight") or right.get("midnight")):
            return
    a, b = (overlap._number_reading(r["serial"]) for r in (left, right))
    bank_number = a and a == b and all(a in issued.get((r["own"], doc), ())
                                      for r in (left, right) for doc in r["documents"])
    x, y = (r["balance"] if r["moving"] else None for r in (left, right))
    equal_balance = x is not None and x == y != 0
    conflict = x is not None and y is not None and x != y
    party = _party(left, right)
    if a and b and a != b:
        return False if equal_balance and party != "apart" else None
    if conflict or party == "apart":
        return False if bank_number else None
    if bank_number and equal_balance:
        times = returns.get((left["own"], left["currency"], left["amount"], left["paid"], left["utc"]), ())
        first = bisect_left(times, left["moment"])
        return first == len(times) or times[first] > right["moment"]
    if fine and party == "same":
        if bank_number or equal_balance:
            return True
        if (a == b and left["balance"] == right["balance"] and
                (not left["note"] or not right["note"] or left["note"] == right["note"])):
            return True
    if equal_balance or bank_number or duration <= NEAR:
        return False


def _has_twin(row, exports, simultaneous):
    """A separate booking in the other file at this exact time takes
    precedence. An endpoint, balance or serial may rule the twin out.
    """
    for twin in simultaneous[row["moment"]]:
        # A flow already present in both files consumes its own copy.
        # It cannot also be the twin of an extra payment in that file.
        if twin["documents"].isdisjoint(exports) or not twin["documents"].isdisjoint(row["documents"]):
            continue
        if (row["serial"] and twin["serial"] and
                overlap._number_reading(row["serial"]) != overlap._number_reading(twin["serial"])):
            continue
        if (row["balance"] is not None and twin["balance"] is not None and row["balance"] != twin["balance"]):
            continue
        if _party(row, twin) != "apart":
            return True
    return False


def _nearby(slot):
    """Candidate positions only. The same eligibility and evidence
    decisions run below, whichever enumerator produced these positions.
    """
    if native.core is None:
        start = 0
        for j, right in enumerate(slot):
            while start < j and right["moment"] - slot[start]["moment"] >= DAY:
                start += 1
            for i in range(start, j):
                if slot[i]["moment"] != right["moment"]:
                    yield i, j
        return

    # Keep exact equality of book values. The Rust index only sees opaque
    # tokens and integer microseconds. No float timestamp or cent rounding.
    tokens = {}

    def code(key):
        return tokens.setdefault(key, len(tokens) + 1) if key else 0

    origin = slot[0]["moment"]
    points = [((row["moment"] - origin) // MICROSECOND, code(row["documents"]),
               code(overlap._number_reading(row["serial"])), code(row["balance"]) if row["moving"] else 0,
               code(row["peer"])) for row in slot]
    index = native.core.CrossWindows(points, NEAR // MICROSECOND, DAY // MICROSECOND)
    while pairs := index.page(4096):
        yield from pairs



def _bands(points):
    """For every moment the complete interval of opposite-side positions."""
    radius = NEAR // MICROSECOND
    if native.core is not None:
        return native.core.cross_bands(points, radius)
    from bisect import bisect_right
    clocks = [[], []]
    for at, side in points:
        clocks[side].append(at)
    return [(bisect_left(clocks[not side], at-radius), bisect_right(clocks[not side], at+radius))
            for at, side in points]


def _weak_blocks(slot, runs):
    """Group interchangeable questions before enumerating the pairs.

    Two disjoint document sets, one counterparty and no number or balance.
    A common instant consumes its rows in both documents (_has_twin).
    All other grades are weak and depend solely on the closed near window.
    Keep the general comparison for sub-second precision upgrades,
    ambiguous midnights and any unlike evidence. The eligibility checks
    on *each* original in supported() still apply.
    """
    if len(slot) < 32:
        return
    first = slot[0]
    party = first["peer"], first["named"]
    if _party(first, first) == "apart":
        return
    documents = {}
    times = []
    origin = first["moment"]
    for row in slot:
        if (row["serial"] or row["balance"] is not None or (row["peer"], row["named"]) != party
                or not row["utc"] and row["moment"].time() == time.min):
            return
        side = documents.setdefault(row["documents"], len(documents))
        if side > 1:
            return
        # Mixed seconds and fractions may change a question into proof.
        if bool(row["moment"].microsecond) != bool(origin.microsecond):
            return
        times.append(((row["moment"] - origin) // MICROSECOND, bool(side)))
    if len(documents) != 2:
        return
    a, b = documents
    if not a.isdisjoint(b):
        return

    kept, points = [], []
    for _, entries in groupby(range(len(slot)), lambda i: times[i][0]):
        indices = list(entries)
        if all(times[i][1] == times[indices[0]][1] for i in indices):
            kept.extend(slot[i] for i in indices)
            points.extend(times[i] for i in indices)
    seen = {}
    for row, (_, side), (low, high) in zip(kept, points, _bands(points), strict=True):
        if low == high:
            continue
        leader = seen.setdefault((side, low, high), row)
        if leader is not row:
            key = leader["id"]
            runs.setdefault(key, [key]).append(row["id"])
    return list(seen.values())


def _prints(slot, runs):
    """All physical occurrences stay addressable. Enumerate identical
    evidence at one instant only once, unfolding after the scope check.
    """
    seen = {}
    for row in slot:
        shape = (row["moment"], row["documents"], row["serial"], row["peer"], row["named"], row["note"],
                 row["balance"], row["moving"], row.get("midnight"))
        first = seen.setdefault(shape, row)
        if first is not row:
            key = first["id"]
            runs.setdefault(key, [key]).append(row["id"])
    return list(seen.values())


def compare(case_id, owners=None):
    """Find candidates only across files. Never match by nearest time
    or consume a competitor because it came first in a scan.
    """
    if owners == []:
        return {}, {}
    documents = _documents(case_id)
    if not documents or not (slots := _slots(case_id, documents, owners)):
        return {}, {}
    _midnight(case_id, slots)
    issued, returns = _context(case_id, documents, slots)
    options, runs = {}, {}
    for slot in slots:
        grouped = _weak_blocks(slot, runs)
        slot = _prints(slot, runs) if grouped is None else grouped
        if len(slot) < 2:
            continue
        simultaneous = defaultdict(list)
        for row in slot:
            simultaneous[row["moment"]].append(row)
        for i, j in _nearby(slot):
            left, right = slot[i], slot[j]
            if not left["documents"].isdisjoint(right["documents"]):
                continue
            grade = _grade(left, right, issued, returns)
            if (grade is None or _has_twin(left, right["documents"], simultaneous)
                    or _has_twin(right, left["documents"], simultaneous)):
                continue
            members = tuple(sorted((left["id"], right["id"])))
            options[members] = bool(grade and not any(flow in runs for flow in members))
    return options, runs


def _batches(members, rows, separate):
    """Partition by all support fields used for a weak question. An
    existing decision route (e.g. a related voucher) keeps its own edge.
    """
    found = defaultdict(list)
    for member in members:
        originals = rows.get(member)
        if not originals or any(not r["kind"] or r["verified"] or r["wallet"] for r in originals):
            continue
        scopes = {row["scope"] for row in originals if row["scope"]}
        if len(scopes) > 1:
            continue
        shas = frozenset(r["member_sha256"] for r in originals)
        key = next(iter(scopes), None), shas, member if member in separate else None
        found[key].append(member)
    return [(scope, shas, tuple(ids)) for (scope, shas, _), ids in found.items()]


def _compatible(left, right):
    for row in (*left, *right):
        numbers = row["issued"]
        if numbers is None or (row["trade"] in numbers.values()
                               and row["trade"] not in overlap.own_readings(numbers).values()):
            return False
    return all(overlap.vector_relation(a["issued"], b["issued"]) != "distinct" for a in left for b in right)


def supported(options, runs, rows, separate):
    """Yield disjoint blocks of eligible pairs, never inferring equal
    payments from their multiplicity. Only an isolated pair can prove one.
    """
    blocks = {}
    for (a, b), proved in options.items():
        for key in (a, b):
            if key not in blocks:
                blocks[key] = _batches(runs.get(key, (key,)), rows, separate)
        for x, first, left in blocks[a]:
            for y, second, right in blocks[b]:
                if (x and y and x != y) or not first.isdisjoint(second):
                    continue
                yield left, right, proved and _compatible(rows[a], rows[b])
