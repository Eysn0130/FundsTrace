"""Two-ledger mirrors: one transfer booked in the payer's and the payee's ledger.

A pair is a display and statistics fold, never an event confirmation. Both
original records stay untouched; withdrawing either source dissolves the pair
on the next rebuild. Rules (ticket P0-1, restoring the v0.1.14 graph rule):

1. Same payer, payee, positive amount, ISO currency and time basis; one record
   from each endpoint's own ledger (self_account is exactly that endpoint).
   Records within one ledger never pair. Each record pairs at most once.
2. Timed records pair FIFO in (clock, id) order within 120 seconds (seconds
   truncated). The earlier record is kept, the later one folded.
   Two records that both declare a scoped event reference of the same scope
   (issuer, channel, business scope) with different numbers are two orders
   of one numbering authority and never pair by rule. Nor do two records
   whose free summaries each name an order number right after an order label
   (订单号, 支付订单, ORDER NO ...) in one shape (same non-digit prefix, same
   length) with different values, such as PAY-0001 and PAY-0002 (v6): the
   canvas never folds by guess, so the pair is left for judgment, where the
   difference lowers the score but the user still decides. Unlabelled
   numbers and a bank's own serial, voucher or teller numbers never block.
3. Remaining records pair on the same source date when at least one side has
   date precision only, in record order, unless that date is the first or last
   day of either ledger's coverage. The timed record (else the lower ID) is kept.

Confirmed and conflicting event members never enter: reference proof wins.
User verdicts are facts about pairs of records and apply before these rules
(see pair_facts, _applies and rebuild).
Records a pair contract left pending (bank posting pairs, single-posting
candidates) fold like any other: the rule needs no reference proof.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict, deque
from datetime import date, timedelta
import hashlib
import json
import re
import unicodedata

from . import db, time_precision
from .table_import import _ISO_CURRENCIES

POLICY = "ledger-mirror-pairs-v7"
TOLERANCE = timedelta(seconds=120)
PENDING_WINDOW = timedelta(hours=24)
GROUP_LIMIT = 64
DAY = timedelta(days=1)
_CURRENCIES_SQL = "(" + ",".join("'" + value + "'" for value in sorted(_ISO_CURRENCIES)) + ")"


def _candidates(case_id):
    """Only keys with records from at least two different own ledgers."""
    return db.q_raw(f"""with base as (
            select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
                f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
                f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
                case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
            from effective_flows f
            where f.case_id=? and f.amount>0 and f.currency in {_CURRENCIES_SQL}
              and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
              and f.payer_account<>f.payee_account
              and f.self_account in (f.payer_account,f.payee_account)
              and coalesce(f.trade_time_utc,f.trade_time) is not null
              and not exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                              and m.status in ('confirmed','conflict'))
        ), keys as (
            select payer_account,payee_account,amount,currency,basis from base
            group by all having count(distinct self_account)>1
        ) select b.* from base b join keys k using (payer_account,payee_account,amount,currency,basis)
        order by coalesce(b.trade_time_utc,b.trade_time),b.id""", [case_id])


def _shift(value, delta):
    """value + delta, held at the first or last representable date or time."""
    try:
        return value + delta
    except OverflowError:
        return type(value).max if delta > timedelta(0) else type(value).min


def _clock(row):
    return row["trade_time_utc"] if row["trade_time_utc"] is not None else row["trade_time"]


def _precision(case_id, rows):
    """Date-only records among midnight candidates, judged like trace review."""
    days = defaultdict(set)
    for row in rows:
        if row["trade_time"] is not None:
            side = row["self_account"] == row["payer_account"]
            days[(row["payer_account"], row["payee_account"], row["amount"], row["currency"], side)].add(
                row["trade_time"].date())

    def opposite_near(row):
        key = (row["payer_account"], row["payee_account"], row["amount"], row["currency"],
               row["self_account"] != row["payer_account"])
        day = row["trade_time"].date()
        return any(_shift(day, DAY * delta) in days.get(key, ()) for delta in (-1, 0, 1))

    midnight = [row["id"] for row in rows if row["trade_time"] is not None
                and row["trade_time"].hour == row["trade_time"].minute == row["trade_time"].second == 0
                and row["trade_time"].microsecond == 0 and opposite_near(row)]
    if not midnight:
        return set()
    evidence = {row["flow_id"]: row for row in db.q_raw("""
        select fs.flow_id,
            json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
            json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
            json_extract_string(r.details_json,'$.sheet') sheet
        from flow_sources fs
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
        where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
        qualify row_number() over (partition by fs.flow_id order by
            (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
        [case_id, midnight])}
    dated = set()
    for row in rows:
        if row["id"] in midnight:
            kind, _ = time_precision.of(row["trade_time"], evidence.get(row["id"]) or {})
            if kind in {"date", "date_or_midnight"}:
                dated.add(row["id"])
    return dated


def _coverage(case_id, accounts):
    if not accounts:
        return {}
    return {row["self_account"]: (row["first_day"], row["last_day"]) for row in db.q_raw("""
        select self_account,min(cast(trade_time as date)) first_day,max(cast(trade_time as date)) last_day
        from effective_flows where case_id=? and self_account in (select unnest(?::varchar[]))
          and trade_time is not null group by self_account""", [case_id, sorted(accounts)])}


def _numbers_contradict(numbers, left, right):
    """Both records state numbers of one scope (or shape), and none is shared.

    ``numbers`` maps a record to {scope: {number}}: declared references by
    their scope, or free-text order numbers by their shape."""
    ours, theirs = numbers.get(left), numbers.get(right)
    return bool(ours and theirs) and any(scope in theirs and not values & theirs[scope] for scope, values in ours.items())


# A closed set of order labels (after width and case folding). A bank's own
# numbering (流水号, 凭证号, 交易单号, 柜员, 日志号, 传票号 ...) is not in it.
# Chinese labels match as substrings, so a longer phrase ending in one
# (网银转账订单号, 全局支付订单) is read too: a known limit, see money-contract.
_ORDER_LABEL = ("支付订单号|支付订单|商户订单号|商户订单|商家订单号|商家订单|交易订单号|交易订单|平台订单号|平台订单"
                "|订单编号|订单号码|订单号|订单|(?<![0-9A-Z])ORDER(?:[ _-]?(?:NO|ID|NUMBER))?(?![A-Z])")
# The number follows its label directly, with only spaces, colons or # between.
_ORDER_NUMBER = re.compile(rf"(?:{_ORDER_LABEL})\.?[\s:#]*([0-9A-Z]+(?:[-_.][0-9A-Z]+)*)")
_ENDPOINT_COLUMNS = ("raw_payer_account", "raw_payee_account", "raw_self_account", "payer_card", "payee_card",
                     "self_card", "self_source_card", "payer_display_account", "payee_display_account",
                     "self_display_account", "payer_account", "payee_account")


def _fold_text(value):
    return unicodedata.normalize("NFKC", value or "").upper()


def _is_date(token):
    """Eight bare digits that read as a 19xx or 20xx calendar date (YYYYMMDD)."""
    if len(token) != 8 or not token.isdigit() or token[:2] not in {"19", "20"}:
        return False
    try:
        date(int(token[:4]), int(token[4:6]), int(token[6:]))
    except ValueError:
        return False
    return True


def _order_numbers(rows):
    """Order numbers each record's free summary names, by shape.

    Only a token right after an order label counts: one with a letter before
    its first digit, or a bare number of at least 8 digits (platform orders)
    other than an 8-digit 19xx/20xx date (YYYYMMDD).
    A shape is (non-digit prefix, length), so PAY-0001 and PAY-0002 share one
    and two records showing only these name two orders. Compared after width
    and case folding. A token equal to the record's own serial (trade_no), or
    to an account or card number of either endpoint as any record of the same
    pair key writes it, is no order number."""
    endpoints = defaultdict(set)
    for row in rows:
        endpoints[(row["payer_account"], row["payee_account"])].update(
            _fold_text(row.get(column)) for column in _ENDPOINT_COLUMNS if row.get(column))
    found = {}
    for row in rows:
        excluded = endpoints[(row["payer_account"], row["payee_account"])] | {_fold_text(row.get("trade_no"))}
        shapes = defaultdict(set)
        for token in _ORDER_NUMBER.findall(_fold_text(row.get("summary"))):
            digit = next((index for index, char in enumerate(token) if char.isdigit()), None)
            if digit is None or token in excluded:
                continue
            prefix = token[:digit]
            if any(char.isalpha() for char in prefix) or token.isdigit() and len(token) >= 8 and not _is_date(token):
                shapes[(prefix, len(token))].add(token)
        if shapes:
            found[row["id"]] = shapes
    return found


def pairs(case_id, held=frozenset(), apart=frozenset()):
    """Return [(kept_id, folded_id, rule)] for the current effective case.

    Records in ``held`` are locked by a user's "same" verdict and take no part.
    ``apart`` holds frozenset({id, id}) pairs a user judged separate: the rules
    never pair those two with each other, but each may pair with other records."""
    rows = [row for row in _candidates(case_id) if row["id"] not in held]
    if not rows:
        return []
    dated = _precision(case_id, rows)
    from . import event_resolution
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows])
    orders = _order_numbers(rows)

    def contradict(left, right):
        return _numbers_contradict(references, left, right) or _numbers_contradict(orders, left, right)

    result, used = [], set()
    queues = defaultdict(deque)
    for row in rows:
        if row["id"] in dated:
            continue
        key = (row["payer_account"], row["payee_account"], row["amount"], row["currency"], row["basis"])
        stamp = _clock(row).replace(microsecond=0)
        queue = queues[key]
        while queue and stamp - queue[0][0] > TOLERANCE:
            queue.popleft()
        partner = next((item for item in queue if item[1] != row["self_account"]
                        and frozenset((item[2], row["id"])) not in apart and not contradict(item[2], row["id"])), None)
        if partner is not None:
            queue.remove(partner)
            kept = partner[2]
            result.append((kept, row["id"], "120s"))
            used.update((kept, row["id"]))
        else:
            queue.append((stamp, row["self_account"], row["id"]))
    if dated:
        rest = [row for row in rows if row["id"] not in used]
        coverage = _coverage(case_id, {row["self_account"] for row in rest})
        days = defaultdict(list)
        for row in rest:
            day = row["trade_time"].date() if row["trade_time"] is not None else None
            if day is not None:
                days[(row["payer_account"], row["payee_account"], row["amount"], row["currency"],
                      row["basis"], day)].append(row)
        for (*_, day), members in days.items():
            if not any(row["id"] in dated for row in members):
                continue
            waiting = deque()
            for row in sorted(members, key=lambda item: item["id"]):
                partner = next((item for item in waiting if item["self_account"] != row["self_account"]
                                and (item["id"] in dated or row["id"] in dated)
                                and frozenset((item["id"], row["id"])) not in apart
                                and not contradict(item["id"], row["id"])), None)
                if partner is None:
                    waiting.append(row)
                    continue
                if any(day in coverage.get(item["self_account"], ()) for item in (partner, row)):
                    # Boundary day of either ledger: left for user judgment (P0-2).
                    waiting.remove(partner)
                    continue
                waiting.remove(partner)
                timed = [item for item in (partner, row) if item["id"] not in dated]
                kept = timed[0] if timed else min(partner, row, key=lambda item: item["id"])
                folded = row if kept is partner else partner
                result.append((kept["id"], folded["id"], "same_day"))
    return result


def _pending_candidates(case_id, used):
    """Opposite own-ledger records of one key left unfolded by the rules."""
    rows = db.q_raw(f"""with base as (
            select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
                f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
                f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
                f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
                case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
            from effective_flows f
            where f.case_id=? and f.amount>0 and f.currency in {_CURRENCIES_SQL}
              and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
              and f.payer_account<>f.payee_account
              and f.self_account in (f.payer_account,f.payee_account)
              and f.trade_time is not null
              -- Two records sharing one scoped reference whose stated facts
              -- differ (a second apart, say) are no confirmed event and no
              -- rule pair, but the user may still judge them.
              and not exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                              and (m.status='confirmed' or m.status='conflict' and m.reason<>'conflicting_event_facts'))
        ), keys as (
            select payer_account,payee_account,amount,currency from base
            group by all having count(distinct self_account)>1
        ) select b.* from base b join keys k using (payer_account,payee_account,amount,currency)
        order by b.trade_time,b.id""", [case_id])
    return [row for row in rows if row["id"] not in used]


class _Union:
    def __init__(self, keys):
        self.parent = {key: key for key in keys}

    def find(self, key):
        root = key
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[key] != root:
            self.parent[key], key = root, self.parent[key]
        return root

    def union(self, left, right):
        a, b = self.find(left), self.find(right)
        if a != b:
            self.parent[a] = b


class _Run:
    """A sorted run of payees with a skip-pointer chain.

    Components link consecutive members at most once; matching removes members
    as they are reached. Both walk the chain to the next unmarked index."""

    def __init__(self, items, value):
        self.items = sorted(items, key=lambda node: (value(node), node["id"]))
        self.values = [value(node) for node in self.items]
        self.position = {node["id"]: index for index, node in enumerate(self.items)}
        self.skip = list(range(len(self.items) + 1))

    def _next(self, index):
        root = index
        while self.skip[root] != root:
            root = self.skip[root]
        while self.skip[index] != root:
            self.skip[index], index = root, self.skip[index]
        return root

    def range(self, low, high):
        return bisect_left(self.values, low), bisect_right(self.values, high)

    def link(self, union, low, high):
        """Union all members in [low, high) (they share one neighbour)."""
        index = self._next(low) if low < high else high
        while index < high - 1:
            union.union(self.items[index]["id"], self.items[index + 1]["id"])
            self.skip[index] = index + 1
            index = self._next(index + 1)

    def first(self, low, high):
        """The first member of [low, high) not yet removed, or None."""
        index = self._next(low)
        return index if index < high else None

    def remove(self, key):
        index = self.position.get(key)
        if index is not None:
            self.skip[index] = index + 1


def _day(node):
    return node["trade_time"].date()


def _index(payees, dated):
    """Payee runs, and each payer's adjacent payees as (run, low, high) ranges.

    Same-basis timed records are adjacent within 24 hours; any other pair
    (a date-only side, or different time bases) on the same or adjacent day."""
    timed = defaultdict(list)
    for node in payees:
        if node["id"] not in dated:
            timed[node["basis"]].append(node)
    clock = {basis: _Run(nodes, _clock) for basis, nodes in timed.items()}
    by_day = {basis: _Run(nodes, _day) for basis, nodes in timed.items()}
    every_day = _Run(payees, _day)
    dated_day = _Run([node for node in payees if node["id"] in dated], _day)

    def ranges(payer):
        day = _day(payer)
        if payer["id"] in dated:
            yield (every_day, *every_day.range(_shift(day, -DAY), _shift(day, DAY)))
            return
        same = clock.get(payer["basis"])
        if same is not None:
            yield (same, *same.range(_shift(_clock(payer), -PENDING_WINDOW), _shift(_clock(payer), PENDING_WINDOW)))
        yield (dated_day, *dated_day.range(_shift(day, -DAY), _shift(day, DAY)))
        for basis, other in by_day.items():
            if basis != payer["basis"]:
                yield (other, *other.range(_shift(day, -DAY), _shift(day, DAY)))

    return ranges, [*clock.values(), *by_day.values(), every_day, dated_day]


def _take(index, payer):
    """Remove and return the first payee still adjacent to this payer."""
    ranges, runs = index
    for run, low, high in ranges(payer):
        found = run.first(low, high)
        if found is not None:
            key = run.items[found]["id"]
            for each in runs:
                each.remove(key)
            return key
    return None


def _components(payers, payees, dated):
    """Connected components of the pending relation, as ([payers], [payees])."""
    union = _Union([node["id"] for node in (*payers, *payees)])
    ranges, _ = _index(payees, dated)
    touched = set()
    for payer in payers:
        for run, low, high in ranges(payer):
            if low < high:
                union.union(payer["id"], run.items[low]["id"])
                run.link(union, low, high)
                touched.add(payer["id"])
    payer_roots = {union.find(node["id"]) for node in payers if node["id"] in touched}
    groups = defaultdict(lambda: ([], []))
    for node in payers:
        if node["id"] in touched:
            groups[union.find(node["id"])][0].append(node)
    for node in payees:
        root = union.find(node["id"])
        # A payee shares a payer's root only through that payer's ranges.
        if root in payer_roots:
            groups[root][1].append(node)
    return [value for value in groups.values() if value[0] and value[1]]


def _matching(payers, payees, dated):
    """Maximum matching (payer id -> payee id).

    Glover's greedy seeds each basis's equal clock windows; Hopcroft-Karp then
    completes it over the implicit neighbour ranges. Payees leave the ranges
    as a phase reaches them, so each phase is near-linear in the group size
    and at most about 2*sqrt(V) phases run."""
    match_payer, match_payee = {}, {}
    by_basis = defaultdict(lambda: ([], []))
    for node in payers:
        if node["id"] not in dated:
            by_basis[node["basis"]][0].append(node)
    for node in payees:
        if node["id"] not in dated:
            by_basis[node["basis"]][1].append(node)
    for left, right in by_basis.values():
        left.sort(key=lambda node: (_clock(node), node["id"]))
        right.sort(key=lambda node: (_clock(node), node["id"]))
        start, queue = 0, deque()
        for payee in right:
            clock = _clock(payee)
            while start < len(left) and _clock(left[start]) <= _shift(clock, PENDING_WINDOW):
                queue.append(left[start])
                start += 1
            while queue and _clock(queue[0]) < _shift(clock, -PENDING_WINDOW):
                queue.popleft()
            if queue:
                payer = queue.popleft()
                match_payer[payer["id"]] = payee["id"]
                match_payee[payee["id"]] = payer["id"]
    by_id = {node["id"]: node for node in payers}
    while True:
        free = [node["id"] for node in payers if node["id"] not in match_payer]
        if not free:
            break
        # Breadth-first layers from every free payer; each payee is reached once.
        reached, depth, frontier, level, found = {}, dict.fromkeys(free, 0), free, 0, False
        index = _index(payees, dated)
        while frontier and not found:
            following = []
            for payer in frontier:
                while (payee := _take(index, by_id[payer])) is not None:
                    reached[payee] = level
                    partner = match_payee.get(payee)
                    if partner is None:
                        found = True
                    else:
                        depth[partner] = level + 1
                        following.append(partner)
            frontier, level = following, level + 1
        if not found:
            break
        last = level - 1
        # Each layer keeps only payees reached at that layer (free ones at the
        # last), so a payer at layer d sees exactly its layered-graph arcs.
        layers = defaultdict(list)
        for node in payees:
            layer = reached.get(node["id"])
            if layer is not None and (layer < last or node["id"] not in match_payee):
                layers[layer].append(node)
        indexes = {layer: _index(nodes, dated) for layer, nodes in layers.items()}
        augmented = False
        for start in free:
            path, payer = [], start
            while True:
                layer = depth[payer]
                payee = _take(indexes[layer], by_id[payer]) if layer in indexes else None
                if payee is None:
                    if not path:
                        break
                    payer = path.pop()[0]  # dead end: its payee is already removed
                    continue
                path.append((payer, payee))
                if layer == last:
                    for left, right in path:
                        match_payer[left], match_payee[right] = right, left
                    augmented = True
                    break
                payer = match_payee[payee]
        if not augmented:
            break
    return match_payer


def _sources(case_id, flow_ids):
    found = defaultdict(set)
    if flow_ids:
        for row in db.q_raw("""select fs.flow_id,fs.source_id,fs.source_row,s.sha256,s.parser_version
                from flow_sources fs join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(flow_ids)]):
            found[row["flow_id"]].add((row["source_id"], int(row["source_row"]), row["sha256"] or "",
                                       row["parser_version"] or ""))
    return found


def group_key(member_ids):
    text = ",".join(str(value) for value in sorted(int(item) for item in member_ids))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _score(sides, matched, dated):
    """Rule score for "one transfer" (P0 initial values; ticket 6 calibrates)."""
    payers, payees = sides
    timed = [pair for pair in matched if pair[2] is not None]
    single = len(payers) == 1 and len(payees) == 1
    if matched and len(timed) == len(matched):
        widest = max(pair[2] for pair in timed)
        if single:
            return 85 if widest <= 600 else 60
        return 60 if widest <= 600 else 30
    if single and matched and all(pair[3] == 0 for pair in matched):
        return 60
    return 30


def _matching_apart(left_rows, right_rows, dated, apart):
    """Maximum matching that never uses a pair in ``apart``: pairs the user
    told apart, or whose scoped references contradict.

    Augmenting paths over the explicit adjacent pairs, payers and payees in
    time order: used only for decidable groups (at most GROUP_LIMIT members)."""
    ranges, _ = _index(right_rows, dated)
    order = {row["id"]: (row["trade_time"], row["id"]) for row in right_rows}
    adjacent = {payer["id"]: sorted({run.items[position]["id"] for run, low, high in ranges(payer) for position in range(low, high)
                                     if frozenset((payer["id"], run.items[position]["id"])) not in apart}, key=order.get)
                for payer in left_rows}
    taken = {}

    def place(payer, seen):
        for payee in adjacent[payer]:
            if payee not in seen:
                seen.add(payee)
                if payee not in taken or place(taken[payee], seen):
                    taken[payee] = payer
                    return True
        return False

    for payer in left_rows:
        place(payer["id"], set())
    return {payer: payee for payee, payer in taken.items()}


def _group(left_rows, right_rows, dated, apart=frozenset(), references=None, orders=None):
    """One judgment group (payer rows, payee rows) with its maximum matching.

    The matching is what a "same" answer states pair by pair, so it skips
    the pairs in ``apart`` (pairs of this group the user judged separate; the
    caller passes only those): only the user may replace such a statement.
    Members it leaves unmatched are stated nothing about."""
    order = lambda row: (row["trade_time"], row["id"])
    left_rows, right_rows = sorted(left_rows, key=order), sorted(right_rows, key=order)
    members = [row["id"] for row in (*left_rows, *right_rows)]
    rows_by_id = {row["id"]: row for row in (*left_rows, *right_rows)}
    # Among several members the algorithm chooses the pairs, so it also skips
    # a pair whose two records declare different numbers of one reference
    # scope. It prefers pairs whose free summaries do not name different
    # orders, but only while that costs no pair: a summary is no scoped
    # reference, so it lowers the score and never takes the answer from the
    # user. One payer and one payee leave no choice: that pair is shown (with
    # its low score) and only the user's own "same" can state it.
    found = {}
    for flag, numbers in (("reference_conflict", references), ("order_conflict", orders)):
        if numbers and 2 < len(members) <= GROUP_LIMIT and any(flow_id in numbers for flow_id in members):
            found[flag] = frozenset(frozenset((left["id"], right["id"])) for left in left_rows for right in right_rows
                                    if _numbers_contradict(numbers, left["id"], right["id"]))
    flags = {flag: True for flag, contradicting in found.items() if contradicting}
    apart = frozenset(apart) | found.get("reference_conflict", frozenset())

    def maximum(excluded):
        return (_matching_apart(left_rows, right_rows, dated, excluded) if len(members) <= GROUP_LIMIT and excluded
                else _matching(left_rows, right_rows, dated))

    matching = maximum(apart)
    if found.get("order_conflict"):
        preferred = maximum(apart | found["order_conflict"])
        if len(preferred) == len(matching):
            matching = preferred
    matched = []
    for left_id, right_id in sorted(matching.items(), key=lambda item: order(rows_by_id[item[0]])):
        left, right = rows_by_id[left_id], rows_by_id[right_id]
        timed = (left["id"] not in dated and right["id"] not in dated and left["basis"] == right["basis"]
                 and abs(_clock(left) - _clock(right)) <= PENDING_WINDOW)
        gap = int(abs((_clock(left) - _clock(right)).total_seconds())) if timed else None
        days = abs((left["trade_time"].date() - right["trade_time"].date()).days)
        candidates = [row for row in (left, right) if row["id"] not in dated]
        kept = (candidates[0] if len(candidates) == 1
                else min(left, right, key=lambda row: (row["trade_time"], row["id"])))
        folded = right if kept is left else left
        matched.append((kept["id"], folded["id"], gap, days))
    oversize = len(members) > GROUP_LIMIT
    score = _score(([row["id"] for row in left_rows], [row["id"] for row in right_rows]), matched, dated)
    facts = {"payer_count": len(left_rows), "payee_count": len(right_rows),
             "amount": format(left_rows[0]["amount"], ".2f"), "currency": left_rows[0]["currency"],
             # Shown pairs stay small; counts cover the whole group.
             "pairs": [{"kept": str(kept), "folded": str(folded), "gap_seconds": gap,
                        "dates": sorted({rows_by_id[kept]["trade_time"].date().isoformat(),
                                         rows_by_id[folded]["trade_time"].date().isoformat()})}
                       for kept, folded, gap, _ in matched[:GROUP_LIMIT]],
             "pair_count": len(matched),
             "least_count": len(members) - len(matched), "separate_count": len(members)}
    facts.update(flags)
    return {"key": group_key(members), "members": members,
            "sides": {row["id"]: "payer" for row in left_rows} | {row["id"]: "payee" for row in right_rows},
            "oversize": oversize, "score": score, "facts": facts,
            "pairs": [(kept, folded) for kept, folded, _, _ in matched]}


def _judged_apart(left_rows, right_rows, dated, apart):
    """Whether every adjacent payer/payee pair of this group was judged separate."""
    ranges, _ = _index(right_rows, dated)
    for payer in left_rows:
        for run, low, high in ranges(payer):
            for position in range(low, high):
                if frozenset((payer["id"], run.items[position]["id"])) not in apart:
                    return False
    return True


def _pending(case_id, used, dated_hint, apart=frozenset()):
    """Register pending judgment groups; return (pairs, groups).

    A group all of whose adjacent pairs the user already judged separate has
    nothing left to ask and carries the verdict "separate"."""
    rows = _pending_candidates(case_id, used)
    if not rows:
        return [], []
    dated = dated_hint | _precision(case_id, rows)
    from . import event_resolution
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows])
    orders = _order_numbers(rows)
    # Told-apart pairs by member, so each group looks only at its own.
    judged = defaultdict(set)
    for pair in apart:
        for flow_id in pair:
            judged[flow_id].add(pair)
    by_key = defaultdict(lambda: ([], []))
    for row in rows:
        by_key[(row["payer_account"], row["payee_account"], row["amount"], row["currency"])][
            0 if row["self_account"] == row["payer_account"] else 1].append(row)
    groups = []
    for payers, payees in by_key.values():
        if not payers or not payees:
            continue
        for left_rows, right_rows in _components(payers, payees, dated):
            members = {row["id"] for row in (*left_rows, *right_rows)}
            own = frozenset(pair for flow_id in members if flow_id in judged for pair in judged[flow_id] if pair <= members)
            # Every adjacent payer/payee pair of this connected group already
            # carries a standing "separate" fact (whichever answers gave them):
            # nothing is left to ask, the group shows as answered "separate".
            answered = bool(own) and all(flow_id in judged for flow_id in members) and _judged_apart(left_rows, right_rows, dated, own)
            # Such a group is shown with its full matching: every pair that a
            # "same" answer would then turn over is one the user told apart
            # personally, and only the user's own "same" on this group does it.
            # In any other group the matching skips the pairs told apart.
            group = _group(left_rows, right_rows, dated, frozenset() if answered else own, references, orders)
            for flag, numbers in (("reference_conflict", references), ("order_conflict", orders)):
                if (group["facts"].get(flag) and not group["pairs"]
                        or any(_numbers_contradict(numbers, kept, folded) for kept, folded in group["pairs"])):
                    # Two numbers of one numbering scope, or two order numbers
                    # of one shape: unlikely one transfer.
                    group["score"] = min(group["score"], 15)
                    group["facts"][flag] = True
            group["verdict"] = "separate" if answered else None
            groups.append(group)
    return [], groups


def _decisions(case_id):
    """Every recorded decision with its members' sides, by decision id."""
    rows = db.q_raw("""select d.decision_id,d.seq,d.verdict,d.actor,m.flow_id,m.side
        from mirror_decisions d join mirror_decision_members m on m.case_id=d.case_id and m.decision_id=d.decision_id
        where d.case_id=?""", [case_id])
    grouped = {}
    for row in rows:
        item = grouped.setdefault(row["decision_id"], {"seq": row["seq"], "verdict": row["verdict"], "actor": row["actor"],
                                                       "sides": {}})
        item["sides"][int(row["flow_id"])] = row["side"]
    return grouped


def pair_facts(case_id, decisions, rows):
    """What the decisions say about pairs of records: {frozenset({id, id}): (relation, decision_id)}.

    A decision is read as facts about pairs. "separate" says every payer-side
    member differs from every payee-side member. "same" on one payer and one
    payee says that pair is one transfer; a "same" over more members (recorded
    before verdicts were written pair by pair) names its pairs only while all
    its members are present to match again, and says nothing otherwise.

    Facts are replayed in the order they were given. A later fact about a pair
    replaces the earlier one, and a new "same" pair replaces any "same" pair
    that shared one of its records. A replaced fact is gone for good: this is
    history, independent of which records are present now, so withdrawing
    something later never brings an older answer back. Which facts apply now is
    the caller's question (both records must still be present)."""
    facts, locked = {}, {}
    for key, item in sorted(decisions.items(), key=lambda entry: entry[1]["seq"]):
        payers = sorted(flow_id for flow_id, side in item["sides"].items() if side == "payer")
        payees = sorted(flow_id for flow_id, side in item["sides"].items() if side == "payee")
        if item["verdict"] == "separate":
            named = [(left, right) for left in payers for right in payees]
        elif len(payers) == 1 and len(payees) == 1:
            named = [(payers[0], payees[0])]
        else:
            members = [rows.get(flow_id) for flow_id in (*payers, *payees)]
            if not payers or not payees or any(row is None for row in members):
                continue
            named = _group(members[:len(payers)], members[len(payers):], _precision(case_id, members))["pairs"]
        for pair in map(frozenset, named):
            if item["verdict"] == "same":
                for flow_id in pair:
                    previous = locked.pop(flow_id, None)
                    if previous is not None and previous != pair:
                        facts.pop(previous, None)
                        locked = {other: held for other, held in locked.items() if held != previous}
                for flow_id in pair:
                    locked[flow_id] = pair
            elif facts.get(pair, ("", ""))[0] == "same":
                locked = {other: held for other, held in locked.items() if held != pair}
            facts[pair] = (item["verdict"], key)
    return facts


def _present(case_id, flow_ids):
    """The named records that are still effective records of this case in the
    two-ledger shape, by id, whatever their event membership.

    ``confirmed`` marks a record a scoped reference now confirms as an event:
    reference proof counts it, so no fact about it is applied meanwhile. Any
    other membership (a reference reused by an unrelated ledger, say) says
    nothing about whether two judged records are one transfer."""
    if not flow_ids:
        return {}
    return {row["id"]: row for row in db.q_raw(f"""
        select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
            f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            exists(select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                   and m.status='confirmed') confirmed
        from effective_flows f
        where f.case_id=? and f.id in (select unnest(?::bigint[])) and f.amount>0 and f.currency in {_CURRENCIES_SQL}
          and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
          and f.payer_account<>f.payee_account
          and f.self_account in (f.payer_account,f.payee_account)
          and f.trade_time is not null""", [case_id, sorted(flow_ids)])}


def _standing(case_id):
    """(facts whose two records are both still present, those rows by id, decisions).

    A fact stands while its two records stand: later imports, withdrawals of
    other records, or a reference conflict found among other ledgers never
    end it (open PR review 4). Whether a standing fact applies now is
    ``_applies``."""
    decisions = _decisions(case_id)
    if not decisions:
        return {}, {}, {}
    rows = _present(case_id, {flow_id for item in decisions.values() for flow_id in item["sides"]})
    facts = {pair: fact for pair, fact in pair_facts(case_id, decisions, rows).items() if all(flow_id in rows for flow_id in pair)}
    return facts, rows, decisions


def _standing_facts(case_id):
    facts, rows, _ = _standing(case_id)
    return facts, rows


def _applies(pair, fact, rows, decisions):
    """Whether a standing fact applies to the records as they are now.

    It waits while a scoped reference confirms either record as an event
    (the event counts it), and a "same" fact also while its two records do
    not sit on one relation: the same payer and payee account, amount and
    currency, one in the payer's own ledger and one in the payee's, on the
    sides the user judged them. Account evidence withdrawn after the answer
    can split them onto two relations; once it returns, the fact applies
    again. A waiting fact still stands and is still carried by packages."""
    members = [rows[flow_id] for flow_id in sorted(pair)]
    if any(row["confirmed"] for row in members):
        return False
    if fact[0] != "same":
        return True
    left, right = members
    if any(left[key] != right[key] for key in ("payer_account", "payee_account", "amount", "currency")):
        return False
    judged = decisions.get(fact[1], {}).get("sides", {})
    return all(judged.get(row["id"]) == ("payer" if row["self_account"] == row["payer_account"] else "payee")
               for row in members) and {judged.get(row["id"]) for row in members} == {"payer", "payee"}


def rebuild(case_id):
    """Replace this case's pairs and pending groups inside the caller's transaction.

    Returns True when the stored pairs or group verdicts changed.
    """
    # The user's facts about pairs of records apply before the rules, for as
    # long as both records of a pair are present, whatever is imported or
    # withdrawn around them (a later import can make a rule applicable to
    # records the user already judged):
    # "same" locks the pair as one transfer and keeps both records out of the
    # rules and of other groups; "separate" keeps the two from pairing with
    # each other under any rule, while each may still pair with other records.
    # Pairs without a fact follow the rules, or are registered for judgment.
    facts, rows, decisions = _standing(case_id)
    locked, held, apart = [], set(), set()
    for pair, fact in sorted(facts.items(), key=lambda entry: sorted(entry[0])):
        if not _applies(pair, fact, rows, decisions):
            continue  # the fact waits (see _applies)
        relation = fact[0]
        if relation == "separate":
            apart.add(pair)
            continue
        members = [rows[flow_id] for flow_id in sorted(pair)]
        payers = [row for row in members if row["self_account"] == row["payer_account"]]
        payees = [row for row in members if row["self_account"] != row["payer_account"]]
        if len(payers) == 1 and len(payees) == 1:
            locked.append({**_group(payers, payees, _precision(case_id, members)), "verdict": "same"})
            held.update(pair)
    found = pairs(case_id, frozenset(held), frozenset(apart))
    used = {flow_id for kept, folded, _ in found for flow_id in (kept, folded)}
    _, groups = _pending(case_id, used | held, set(), frozenset(apart))
    groups += locked
    sources = _sources(case_id, {member for group in groups for member in group["members"]})
    for group in groups:
        # Until judged, a possible same transfer stays as the records show
        # it (each side counts); only a "same" decision folds it (P0-3, v4).
        if group["verdict"] == "same":
            found.extend((kept, folded, "decided_same") for kept, folded in group["pairs"])
    stored_groups = {(row["group_key"], row["verdict"]) for row in db.q_raw(
        "select group_key,verdict from mirror_groups where case_id=?", [case_id])}
    db.x("delete from mirror_groups where case_id=?", [case_id])
    db.x("delete from mirror_group_members where case_id=?", [case_id])
    if groups:
        rows = [(group["key"], not group["oversize"], json.dumps([str(value) for value in sorted(group["members"])]),
                 hashlib.sha256(json.dumps(sorted((flow_id, *source) for flow_id in group["members"]
                                                  for source in sorted(sources.get(flow_id, ()))),
                                           default=str).encode()).hexdigest()[:32],
                 group["oversize"], group["score"], json.dumps(group["facts"], ensure_ascii=False), group["verdict"])
                for group in groups]
        columns = [list(column) for column in zip(*rows)]
        # One statement over parallel arrays: executemany writes row by row.
        db.x("""insert into mirror_groups(case_id,group_key,stage,question,candidates,candidates_complete,
                location_json,source_revision,oversize,score_same,facts_json,policy,verdict)
                select ?,unnest(?::varchar[]),'same_pair','same_transfer','["same","separate"]',unnest(?::boolean[]),
                    unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::boolean[]),unnest(?::smallint[]),
                    unnest(?::varchar[]),?,unnest(?::varchar[])""",
             [case_id, *columns[:7], POLICY, columns[7]])
        members = [(flow_id, group["key"], group["sides"][flow_id]) for group in groups for flow_id in group["members"]]
        db.x("""insert into mirror_group_members(case_id,flow_id,group_key,side)
                select ?,unnest(?::bigint[]),unnest(?::varchar[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*members))])
    changed_groups = stored_groups != {(group["key"], group["verdict"]) for group in groups}
    before = {(row["flow_id"], row["kept_id"], row["peer_id"], row["rule"]) for row in db.q_raw(
        "select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=?", [case_id])}
    after = {(folded, kept, kept, rule) for kept, folded, rule in found} | {
        (kept, kept, folded, rule) for kept, folded, rule in found}
    db.x("delete from mirror_pairs where case_id=?", [case_id])
    if found:
        values = [(folded, kept, kept, rule) for kept, folded, rule in found]
        values += [(kept, kept, folded, rule) for kept, folded, rule in found]
        db.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule)
                select ?,unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::bigint[]),unnest(?::varchar[])""",
             [case_id, *map(list, zip(*values))])
    db.x("insert into mirror_state(case_id,policy) values (?,?) on conflict(case_id) do update set policy=excluded.policy",
         [case_id, POLICY])
    return before != after or changed_groups


def ensure():
    """Startup: compute pairs for cases written before this policy existed."""
    from . import analysis_snapshot
    stale = db.q_raw("""select c.id case_id from cases c left join mirror_state m on m.case_id=c.id
        where coalesce(m.policy,'')<>? and exists(select 1 from flows f where f.case_id=c.id)""", [POLICY])
    if stale:
        # One case per transaction: a startup stopped midway keeps the cases
        # already done, and the next start continues with the rest.
        for row in stale:
            with db.transaction():
                # Only a case whose counts actually change gets a new revision.
                if rebuild(row["case_id"]):
                    analysis_snapshot.invalidate(row["case_id"], refresh_source_index=False)
        db.con().execute("checkpoint")


_ROW_SQL = """select f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,
        f.trade_time,f.trade_time_utc,f.summary,f.trade_no,
        f.raw_payer_account,f.raw_payee_account,f.raw_self_account,f.payer_card,f.payee_card,f.self_card,
        f.self_source_card,f.payer_display_account,f.payee_display_account,f.self_display_account,
        case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
    from effective_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))"""
PAIR_PAGE = 20
PAIR_PAGE_LIMIT = 64
OVERSIZE_REFUSAL = '该组记录过多，不能整组认定；请逐对认定（scope: "pair"）'


def _group_pairs(case_id, group_key):
    """Every adjacent payer/payee pair of one stored group, described.

    Returns None when no such group is stored. A pair is adjacent as in the
    group's own relation (same-basis clocks within 24 hours, else the same or
    an adjacent day). ``suggested`` marks the pairs a whole-group "same"
    states; ``judged`` a standing "separate" fact about the pair."""
    sides = {int(row["flow_id"]): row["side"] for row in db.q_raw(
        "select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case_id, group_key])}
    if not sides:
        return None
    rows = {row["id"]: row for row in db.q_raw(_ROW_SQL, [case_id, sorted(sides)])}
    payers = [rows[flow_id] for flow_id, side in sides.items() if side == "payer" and flow_id in rows]
    payees = [rows[flow_id] for flow_id, side in sides.items() if side == "payee" and flow_id in rows]
    if not payers or not payees:
        return []
    dated = _precision(case_id, [*payers, *payees])
    ranges, _ = _index(payees, dated)
    adjacent = list(dict.fromkeys((payer["id"], run.items[position]["id"]) for payer in payers
                                  for run, low, high in ranges(payer) for position in range(low, high)))
    from . import event_resolution
    references = event_resolution.declared_references(case_id, list(rows))
    orders = _order_numbers(list(rows.values()))
    standing, _ = _standing_facts(case_id)
    apart = frozenset(pair for pair, (relation, _) in standing.items() if relation == "separate" and pair <= set(rows))
    suggested = {frozenset(pair) for pair in _group(payers, payees, dated, apart, references, orders)["pairs"]} - apart
    result = []
    for payer_id, payee_id in adjacent:
        left, right = rows[payer_id], rows[payee_id]
        timed = (payer_id not in dated and payee_id not in dated and left["basis"] == right["basis"])
        pair = frozenset((payer_id, payee_id))
        result.append({"payer": left, "payee": right, "suggested": pair in suggested,
                       "gap_seconds": int(abs((_clock(left) - _clock(right)).total_seconds())) if timed else None,
                       "reference_conflict": _numbers_contradict(references, payer_id, payee_id),
                       "order_conflict": _numbers_contradict(orders, payer_id, payee_id),
                       "judged": "separate" if pair in apart else None})
    return result


def _pair_row(row):
    return {"id": str(row["id"]), "trade_time": row["trade_time"].isoformat(sep=" ") if row["trade_time"] else None,
            "amount": format(row["amount"], ".2f"), "currency": row["currency"], "summary": row["summary"] or ""}


def pair_page(case_id, group_key, offset=0, limit=PAIR_PAGE, anchor=None):
    """One page of a pending group's candidate pairs, for naming one pair.

    Pairs holding the anchor record come first, then the suggested pairs, then
    the rest by time. Raises 409 ``mirror_group_changed`` when the group is
    no longer stored."""
    from .services.cases import ServiceError
    found = _group_pairs(case_id, group_key)
    if found is None:
        raise ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    anchor = None if anchor is None else int(anchor)
    found.sort(key=lambda item: (anchor not in (item["payer"]["id"], item["payee"]["id"]), not item["suggested"],
                                 item["payer"]["trade_time"], item["payer"]["id"],
                                 item["payee"]["trade_time"], item["payee"]["id"]))
    limit = max(1, min(int(limit), PAIR_PAGE_LIMIT))
    return {"group_key": group_key, "anchor": None if anchor is None else str(anchor),
            "total": len(found), "offset": offset, "limit": limit,
            "items": [{**item, "payer": _pair_row(item["payer"]), "payee": _pair_row(item["payee"])}
                      for item in found[offset:offset + limit]]}


def decide(case_id, group, member_ids, verdict, expected_revision, *, actor="user", scope="group"):
    """Record one same-pair decision (append-only) and refresh the folds.

    Only the user writes in P0-2; the caller never chooses the actor. A stale
    analysis revision, a changed group or an oversized group is refused (409),
    so a repeated click applies once.

    ``scope="pair"`` names one payer and one payee record of the group, any
    adjacent pair the user chooses (open PR review 7): the verdict is stated
    about that pair only. It works for oversized groups too, so each request
    stays within the request's member limit. A whole-group answer is refused
    (409, ``mirror_pair_scope_required``) for an oversized group, and "same"
    also when the suggested pairs do not pair every member.
    """
    from datetime import datetime, timezone
    from uuid import uuid4
    from fastapi import HTTPException
    from . import analysis_snapshot
    # Refusals the modal explains (or that point to a pair answer) are
    # service errors: v1 passes their code and message through, while it
    # rewrites an HTTP 409 detail into a generic message.
    from .services.cases import ServiceError
    if verdict not in {"same", "separate"}:
        raise HTTPException(422, "认定只能是同一笔或两笔")
    if scope not in {"group", "pair"}:
        raise HTTPException(422, "认定范围只能是整组或一对")
    named = {int(value) for value in member_ids}
    if scope == "pair" and (len(named) != 2 or len(member_ids) != 2):
        raise ServiceError(422, "mirror_pair_sides", "逐对认定须恰好指定付款、收款各一条记录")
    changed = ServiceError(409, "mirror_group_changed", "同笔分组已变化，请重新打开追踪核对")
    with db._lock, db.transaction():
        if analysis_snapshot.revision(case_id) != expected_revision:
            raise ServiceError(409, "analysis_revision_stale", "分析已更新，请重新打开追踪核对后再认定")
        rows = db.q_raw("select oversize,score_same,facts_json from mirror_groups where case_id=? and group_key=?",
                        [case_id, group])
        members = {int(row["flow_id"]): row["side"] for row in db.q_raw(
            "select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case_id, group])}
        if not rows:
            raise changed
        if scope == "group" and rows[0]["oversize"]:
            # The stored group is over the member limit: never answered whole.
            raise ServiceError(409, "mirror_pair_scope_required", OVERSIZE_REFUSAL)
        if set(members) != named if scope == "group" else not named <= set(members):
            raise changed
        facts = json.loads(rows[0]["facts_json"])
        standing, _ = _standing_facts(case_id)
        if scope == "pair":
            if {members[flow_id] for flow_id in named} != {"payer", "payee"}:
                raise ServiceError(409, "mirror_pair_sides", "逐对认定须指定付款、收款各一条记录")
            payer, payee = sorted(named, key=lambda flow_id: members[flow_id] != "payer")
            pair = next((item for item in _group_pairs(case_id, group) or ()
                         if (item["payer"]["id"], item["payee"]["id"]) == (payer, payee)), None)
            if pair is None:
                raise ServiceError(409, "mirror_pair_not_adjacent", "这两条记录不在同一候选范围内（时间相隔过远），不能认定为一对")
            if standing.get(frozenset(named), ("", ""))[0] == verdict:
                raise ServiceError(409, "mirror_pair_already_judged",
                                   "这一对已有相同认定" if verdict == "separate" else "这一对已认定为同一笔")
            stated = [[payer, payee]]
            # The basis keeps the group's flags and this pair's gap and dates.
            facts = {**{key: value for key, value in facts.items() if key not in {"pairs", "pair_count", "least_count",
                                                                                   "separate_count"}},
                     "named_pair": True, "reference_conflict": pair["reference_conflict"],
                     "order_conflict": pair["order_conflict"],
                     "pairs": [{"gap_seconds": pair["gap_seconds"],
                                "dates": sorted({pair["payer"]["trade_time"].date().isoformat(),
                                                 pair["payee"]["trade_time"].date().isoformat()})}]}
        else:
            pair_hint = '请逐对认定（scope: "pair"）'
            # "Separate" is one statement about every payer/payee pair of the
            # group. "Same" states exactly the pairs the user was shown as one
            # transfer, each recorded on its own so it stands or lapses with its
            # two records. It is accepted only when those pairs pair every
            # member: otherwise the suggestion, not the user, would choose
            # which record is the counterpart (open PR review 7).
            stated = ([sorted(members)] if verdict == "separate" else
                      [[int(pair["kept"]), int(pair["folded"])] for pair in facts.get("pairs", ())])
            if any(flow_id not in members for pair in stated for flow_id in pair):
                raise changed
            if not stated:
                raise ServiceError(409, "mirror_pair_scope_required",
                                   f"两侧参考号同域不同号，没有可按同一批合并的配对；可认定各自独立，或{pair_hint}"
                                   if facts.get("reference_conflict") else
                                   f"这些记录此前已逐对认定为不是同一笔，没有可按同一批合并的配对；如需改答，{pair_hint}")
            if verdict == "same" and {flow_id for pair in stated for flow_id in pair} != set(members):
                raise ServiceError(409, "mirror_pair_scope_required",
                                   f"建议配对不能配齐全部成员（两侧条数不同或有记录配不上），不能整组认定为同一批；{pair_hint}")
            # Record IDs are renumbered across case packages; keep only facts.
            facts["pairs"] = [{"gap_seconds": pair["gap_seconds"], "dates": pair["dates"]} for pair in facts.get("pairs", ())]
        sources = _sources(case_id, {flow_id for pair in stated for flow_id in pair})
        seq = db.q_raw("select coalesce(max(seq),0)+1 n from mirror_decisions where case_id=?", [case_id])[0]["n"]
        basis = json.dumps({"facts": facts, "score_same": rows[0]["score_same"]}, ensure_ascii=False)
        now, decision_ids = datetime.now(timezone.utc).replace(tzinfo=None), []
        for offset, stated_members in enumerate(stated):
            decision_ids.append(uuid4().hex)
            replaced = next((fact[1] for pair, fact in sorted(standing.items(), key=lambda entry: sorted(entry[0]))
                             if pair <= set(stated_members)), None)
            db.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,score_same,basis_json,policy,
                    created_at_utc,supersedes) values (?,?,?,?,?,?,?,?,?,?)""",
                 [case_id, decision_ids[-1], seq + offset, verdict, actor, rows[0]["score_same"], basis, POLICY, now, replaced])
            db.executemany("""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
                    sha256,parser_version) values (?,?,?,?,?,?,?,?)""",
                [(case_id, decision_ids[-1], flow_id, members[flow_id], *source)
                 for flow_id in stated_members for source in (sorted(sources.get(flow_id, ())) or [("", 0, "", "")])])
        decision_id = decision_ids[0]
        rebuild(case_id)
        analysis_snapshot.invalidate(case_id, refresh_source_index=False)
        revision = analysis_snapshot.revision(case_id)
    return {"decision_id": decision_id, "group_key": group, "verdict": verdict, "analysis_revision": revision}


def pending_on_canvas(case_id, canvas_id, *, flow_ids=None):
    """Undecided groups with tracked members on both sides of this canvas.

    Oversized groups are listed too, marked ``oversize``: they are never
    answered as a whole, but each of their pairs can be named (open PR
    review 7), so the canvas marks them like any other group. With
    ``flow_ids`` (the records an export shows) both sides must also be among
    those records."""
    shown = None if flow_ids is None else sorted({int(value) for value in flow_ids})
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,g.oversize,m.flow_id,m.side,
            exists(select 1 from tracked_flows t where t.case_id=m.case_id and t.canvas_id=? and t.flow_id=m.flow_id)
                and (?::bigint[] is null or list_contains(?::bigint[],m.flow_id)) tracked
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.verdict is null
          and g.group_key in (select m2.group_key from mirror_group_members m2 join tracked_flows t
              on t.case_id=m2.case_id and t.flow_id=m2.flow_id and t.canvas_id=? where m2.case_id=?)
        order by g.group_key,m.flow_id""", [canvas_id, shown, shown, case_id, canvas_id, case_id])
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"group_key": row["group_key"], "score_same": row["score_same"],
                                                    "facts": json.loads(row["facts_json"]), "oversize": bool(row["oversize"]),
                                                    "payer_ids": [], "payee_ids": [], "tracked_sides": set()})
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
        if row["tracked"]:
            item["tracked_sides"].add(row["side"])
    return [{**{key: value for key, value in item.items() if key != "tracked_sides"},
             "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int)}
            for item in groups.values() if item["tracked_sides"] == {"payer", "payee"}]


def groups_for_rows(case_id, flow_ids):
    """Groups touching these records, with their current verdict (context modal)."""
    if not flow_ids:
        return []
    keys = [row["group_key"] for row in db.q_raw(
        "select distinct group_key from mirror_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))",
        [case_id, sorted({int(value) for value in flow_ids})])]
    if not keys:
        return []
    rows = db.q_raw("""select g.group_key,g.score_same,g.facts_json,g.verdict,g.oversize,m.flow_id,m.side
        from mirror_groups g join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.group_key in (select unnest(?::varchar[])) order by g.group_key,m.flow_id""",
        [case_id, keys])
    groups = {}
    for row in rows:
        item = groups.setdefault(row["group_key"], {"group_key": row["group_key"], "score_same": row["score_same"],
                                                    "facts": json.loads(row["facts_json"]), "verdict": row["verdict"],
                                                    "oversize": row["oversize"], "payer_ids": [], "payee_ids": []})
        item[row["side"] + "_ids"].append(str(row["flow_id"]))
    return [{**item, "member_ids": sorted(item["payer_ids"] + item["payee_ids"], key=int)} for item in groups.values()]


def undecided_count(case_id, canvas_id=None, flow_ids=None):
    """Undecided groups for export notes: case-wide, with both sides on a
    canvas, or with both sides among the records of that canvas an export shows."""
    if canvas_id is not None:
        return len(pending_on_canvas(case_id, canvas_id, flow_ids=flow_ids))
    return db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [case_id])[0]["n"]


def least_count_note(count):
    return f"{count} 组可能为同一笔的两侧记录尚未认定，暂按原始记录分别计" if count else ""


def valid_decision_ids(case_id):
    """Decisions that still state a standing fact: the only ones a package carries."""
    facts, _ = _standing_facts(case_id)
    return sorted({decision_id for _, decision_id in facts.values()})
