"""Which identifiers name one ledger (``ledger-identity-v1``).

A node of the canvas is one ledger: one running balance. An account number
and a card number are identifiers of it. A ledger may carry several (a
replaced card, rows that write only the card), and one identifier may serve
several ledgers (a card bound to two wallets), so no identifier is taken as
the ledger and two are never joined for standing together or for a shared
name. Two identifiers are one ledger only where the originals exclude the
other reading, that they are two ledgers:

``bridges``
    Inside one table region a run of rows under another identifier (or under
    none) lies between two rows of one identifier, every link closes to the
    cent, and the run moved the balance. Two ledgers would not carry each
    other's movements. The import fills a blank own-identity cell by the same
    function.
``copies``
    Two exports of one ledger under two identifiers: the same legs, and
    everything either export adds fits the one balance chain.

A name only ever keeps identifiers apart. ``bridges`` and ``copies`` are pure.
``refresh`` reads a case with them and stores what it finds in derived
tables: the identities, every coinciding pair with its verdict or the reason
no rule joins it, and the records that state one leg more than once.
"""
from collections import Counter
from decimal import Decimal
from typing import NamedTuple

from . import balance_chain

POLICY = "ledger-identity-v1"


class Bar(NamedTuple):
    """What the shared legs inside one closed stretch must show for two exports to be one ledger by rule."""
    rows: int
    balances: int
    counters: int
    # Legs in each direction, distinct dates and distinct amounts.
    each_way: int
    days: int
    amounts: int


# Advisor reviews of 2026-12-16, to be calibrated on real originals before
# the rule reads for a release. The coincidence has to be one that two
# scripted accounts do not show: long, to the second, across days, amounts
# and counterparties, both ways. A serial does not lower it: real ledgers
# leave it off some rows and repeat it on others, and a batch number stands
# once on each payee's ledger. Serials only ever speak against a pair.
BAR = Bar(rows=50, balances=20, counters=5, each_way=5, days=7, amounts=5)
# Choices tried beyond one per row when legs of one instant can be ordered in
# several ways; past it the order is left unsettled, which proves nothing
# either way.
ORDER_BUDGET = 20_000


class Bridge(NamedTuple):
    """Rows ``start..end`` (physical, inclusive) carried between two rows of ``outer``."""
    start: int
    end: int
    outer: object
    # The run's own key; None where its rows state no own identity.
    inner: object


def bridges(keys, entries):
    """The runs of one table region that the balance chain carries between two rows of another key.

    ``keys[i]`` is the ledger key of physical row ``i`` (None: the row's own
    identity cells are blank) and ``entries[i]`` its ``balance_chain.Entry``.
    A row that cannot be compared (another currency, a reversal, a cancelled
    or unreadable row) is given as ``Entry(None, ())`` and breaks the chain
    where it stands. A run is a maximal stretch of rows under one key. It is
    a bridge when the rows right before and right after it carry the same
    other key, all of them lie in one closed, oriented segment of the region's
    chain, and the run's net movement is not zero: the outer key's next row
    continues from the balance the run left, which a separate ledger would
    not do. A run at the edge of the region, a single crossing and a run that
    nets to zero prove nothing.
    """
    keys, entries = list(keys), list(entries)
    if len(keys) != len(entries):
        raise ValueError("one key per row")
    chain = balance_chain.analyse(entries)
    found, start = [], 0
    for end in range(len(keys)):
        if end + 1 < len(keys) and keys[end + 1] == keys[start]:
            continue
        run, start = (start, end), end + 1
        first, last = run
        if first == 0 or last + 1 >= len(keys):
            continue
        outer = keys[first - 1]
        if outer is None or outer != keys[last + 1] or outer == keys[first]:
            continue
        segment = chain.segment[first - 1]
        if segment is None or any(chain.segment[index] != segment for index in range(first, last + 2)):
            continue
        before, after = ((first - 1, last) if chain.order[first] == "forward" else (last + 1, first))
        if entries[after].balance != entries[before].balance:
            found.append(Bridge(first, last, outer, keys[first]))
    return found


class Leg(NamedTuple):
    """One posting as an export of its ledger states it."""
    # The declared transaction serial as written; None or blank where the row has none.
    serial: str | None
    # ``balance_chain.clock`` of the row: (domain, stamp, date only).
    clock: tuple
    # +1 for a credit of the ledger, -1 for a debit.
    direction: int
    amount: Decimal
    balance: Decimal | None
    currency: str
    # The counterparty identifier as written.
    counter: str
    # Whether the original writes this time to the second (False: a date, or a whole minute).
    to_second: bool = True


class Copies(NamedTuple):
    """Whether two exports are one ledger: ``same`` by rule, else ``open`` with the reason."""
    status: str
    reason: str | None
    shared: int
    only_left: int
    only_right: int
    # Counts only, for calibration: legs numbered alike and twins, what a serial differs in, what the
    # longest closed stretch shows of the bar, and legs that differ between the exports in one thing.
    detail: str = ""


def _before(leg):
    return leg.balance - leg.direction * leg.amount


class _Unsettled(Exception):
    """The orders of one instant's legs were not all tried within ``ORDER_BUDGET``."""


def _posting_order(rows):
    """One order the clocks allow in which ``[(leg, shared)]`` post as one ledger, or None.

    A link that does not close is accepted only between two legs both exports
    hold: that break is in each export already. A leg only one export holds
    must continue from the balance before it and hand its own balance on.
    A closing link is always tried before a break.
    """
    days = {}
    for index, (leg, _) in enumerate(rows):
        days.setdefault(leg.clock[1].date(), []).append(index)
    day_of, dateless, timed, slot, opening = {}, [], [], {}, []
    for number, day in enumerate(sorted(days)):
        members = days[day]
        clocks = sorted({rows[index][0].clock[1] for index in members if not rows[index][0].clock[2]})
        place = {stamp: position for position, stamp in enumerate(clocks)}
        dateless.append([index for index in members if rows[index][0].clock[2]])
        timed.append([[] for _ in clocks])
        opening.append({})
        for index in members:
            day_of[index] = number
            opening[number].setdefault(_before(rows[index][0]), []).append(index)
            if not rows[index][0].clock[2]:
                slot[index] = place[rows[index][0].clock[1]]
                timed[number][slot[index]].append(index)
    # Per day: the legs not yet posted, those of each instant, and the earliest instant still holding one.
    left_in = [len(days[day]) for day in sorted(days)]
    waiting = [[len(members) for members in instants] for instants in timed]
    earliest = [0] * len(left_in)
    used, order, stack, budget, today = [False] * len(rows), [], [], len(rows) + ORDER_BUDGET, 0

    def free(index):
        # A leg written with its time waits for every earlier timed leg of its day; a date-only leg for none.
        return not used[index] and (index not in slot or slot[index] == earliest[today])

    def candidates():
        if order:
            current, shared = rows[order[-1]]
            closing = [index for index in opening[today].get(current.balance, ()) if free(index)]
            if closing or not shared:
                return closing
        instant = timed[today][earliest[today]] if earliest[today] < len(timed[today]) else ()
        return [index for index in (*dateless[today], *instant) if not used[index] and (not order or rows[index][1])]

    def post(index, by):
        used[index] = by > 0
        day = day_of[index]
        left_in[day] -= by
        if index in slot:
            waiting[day][slot[index]] -= by
            if by < 0:
                earliest[day] = min(earliest[day], slot[index])
            while earliest[day] < len(waiting[day]) and not waiting[day][earliest[day]]:
                earliest[day] += 1

    while len(order) < len(rows):
        budget -= 1
        if budget < 0:
            raise _Unsettled
        while not left_in[today]:
            today += 1
        options = candidates()
        while not options:
            if not stack:
                return None
            options = stack.pop()
            undone = order.pop()
            post(undone, -1)
            today = day_of[undone]
        stack.append(options[1:])
        order.append(options[0])
        post(options[0], 1)
    return order


def _serial(leg):
    return (leg.serial or "").strip()


def _shown(legs):
    """What ``legs`` show of each thing a ``Bar`` asks: legs of an amount, written to the second."""
    legs = [leg for leg in legs if leg.amount and leg.to_second and not leg.clock[2]]
    return {"rows": len(legs), "balances": len({leg.balance for leg in legs}),
            "counters": len({leg.counter.strip() for leg in legs} - {""}),
            "each_way": min(sum(leg.direction == way for leg in legs) for way in (1, -1)),
            "days": len({leg.clock[1].date() for leg in legs}), "amounts": len({leg.amount for leg in legs})}


def copies(left, right, *, bar=BAR):
    """Whether two exports, under two ledger keys, are one ledger seen twice.

    A leg is shared when both exports hold it with serial, clock, direction,
    amount, balance, currency and counterparty equal; shared legs are read
    inside the days both exports cover. ``same`` needs all of:

    - The two exports, the shared legs taken once, post as one ledger
      (``_posting_order``), so a leg one export lacks is a row left out of
      that export, not a posting of another ledger.
    - One stretch of that order in which every link closes holds shared legs
      that meet ``bar``, counting legs of an amount whose time is written to
      the second. The count is taken inside one closed stretch because
      shared legs that no link joins prove no common balance: two accounts
      paid by one payer under one batch number show the same rows period
      after period, and the same running totals where neither pays out, yet
      never the same dealings with many others.
    - No serial speaks against it. A serial is read leg by leg and only
      where it stands on one leg of its export (a leg without one, or under a
      number its ledger repeats, as a batch number, a reversal or a fee
      under the number of its posting, is no reason either way). One such
      number on a leg of each export, in one direction, with anything else
      different, is one number on two postings (``copy_serial_differs``; in
      opposite directions they are the two legs of a transfer, which the
      caller reads). Two legs equal in all but such a number are two
      postings that look alike: beside legs the two exports number alike
      the pair is refused (``copy_twin_serials``), without any it is two
      numberings and left to a later judgement (``copy_two_numberings``).

    The caller still applies what no pair of exports can show: names,
    members paying each other and a serial that tells no single leg
    elsewhere in the case. An ``open`` reason names what stood against the
    pair or what the longest stretch lacked (``copy_short_<what>``).
    """
    left, right = list(left), list(right)
    if not left or not right:
        return Copies("open", "copy_no_overlap", 0, len(left), len(right))
    if len({leg.clock[0] for leg in (*left, *right)}) != 1:
        return Copies("open", "copy_clock_basis", 0, len(left), len(right))
    alone = [{leg for leg in side if _serial(leg) and written[_serial(leg)] == 1}
             for side in (left, right) for written in [Counter(map(_serial, side))]]
    ours = {_serial(leg): leg for leg in alone[0]}
    differing = [(ours[_serial(leg)], leg) for leg in alone[1] if _serial(leg) in ours
                 and ours[_serial(leg)] != leg and ours[_serial(leg)].direction == leg.direction]
    numbered = sum(ours.get(_serial(leg)) == leg for leg in alone[1])
    unnumbered = {leg._replace(serial=None) for leg in alone[0] if ours[_serial(leg)] not in alone[1]}
    twins = sum(leg._replace(serial=None) in unnumbered for leg in alone[1] if ours.get(_serial(leg)) != leg)
    first = max(min(leg.clock[1].date() for leg in side) for side in (left, right))
    last = min(max(leg.clock[1].date() for leg in side) for side in (left, right))
    left, right = ([leg for leg in side if first <= leg.clock[1].date() <= last] for side in (left, right))
    held = Counter(left) & Counter(right)
    shared = sum(held.values())
    only = [list((Counter(side) - held).elements()) for side in (left, right)]

    def verdict(status, reason=None, legs=None):
        detail = f"numbered={numbered} twins={twins}"
        if differing:
            fields = Counter(name for pair in differing for name, one, other in zip(Leg._fields, *pair) if one != other)
            detail += " differs " + " ".join(f"{name}={count}" for name, count in sorted(fields.items()))
        if legs is not None:
            detail += " " + " ".join(f"{name}={count}" for name, count in _shown(legs).items())
        # Legs one export holds that the other holds with a single thing written differently.
        near = {name: sum((Counter(leg._replace(**{name: None}, to_second=name != "clock" and leg.to_second)
                                   for leg in only[0])
                           & Counter(leg._replace(**{name: None}, to_second=name != "clock" and leg.to_second)
                                     for leg in only[1])).values())
                for name in Leg._fields[:-1] if only[0] and only[1]}
        if any(near.values()):
            detail += " near " + " ".join(f"{name}={count}" for name, count in near.items() if count)
        return Copies(status, reason, shared, len(only[0]), len(only[1]), detail)

    def short(legs):
        shown = _shown(legs)
        return next(("copy_short_" + name for name in shown if shown[name] < getattr(bar, name)), None)

    if differing:
        return verdict("open", "copy_serial_differs")
    if twins:
        return verdict("open", "copy_twin_serials" if numbered else "copy_two_numberings")
    if not shared:
        return verdict("open", "copy_no_overlap")
    if any(leg.balance is None for leg in (*left, *right)):
        return verdict("open", "copy_balance_missing")
    if reason := short(held.elements()):
        return verdict("open", reason, list(held.elements()))
    union = [(leg, True) for leg in held.elements()] + [(leg, False) for side in only for leg in side]
    try:
        order = _posting_order(union)
    except _Unsettled:
        return verdict("open", "copy_order_unsettled")
    if order is None:
        return verdict("open", "copy_union_open")
    stretches = []
    for position, index in enumerate(order):
        if not position or _before(union[index][0]) != union[order[position - 1]][0].balance:
            stretches.append([])
        if union[index][1]:
            stretches[-1].append(union[index][0])
    stretches.sort(key=len, reverse=True)
    reasons = [short(legs) for legs in stretches]
    met = reasons.index(None) if None in reasons else 0
    return verdict("open" if reasons[met] else "same", reasons[met], stretches[met])


# ---------------------------------------------------------------------------
# The case reading. The tables are derived and written in the caller's
# transaction (event_resolution.rebuild), before events and folds are rebuilt.

# What speaks against two keys being one ledger, beyond their not being proved one: a class holding
# such a pair is dissolved.
CLASHES = frozenset({"copy_union_open", "copy_serial_differs", "copy_twin_serials", "names_differ", "members_transact"})
# A leg that more ledgers than this state alike is a batch leg (one payer, one
# number, many payees): its ledgers are not compared for it.
PAIR_FAN = 16

_OWN = """select id,self_account k,raw_self_account raw_k,coalesce(trim(trade_no),'') serial,trade_time,trade_time_utc,
        amount,currency,balance,
        case when payee_account=self_account and payer_account<>self_account then 1
             when payer_account=self_account and payee_account<>self_account then -1 end dir,
        coalesce(case when payee_account=self_account then raw_payer_account else raw_payee_account end,'') counter,
        trim(coalesce(self_name,'')) own_name
    from effective_flows where case_id=? and coalesce(self_account,'')<>''"""
# What makes two records one leg, and a compact key of it for the first pass over a case.
_LEG = "serial,trade_time,trade_time_utc,amount,currency,balance,dir,counter"
_COUNTED = "trade_time is not null and balance is not null and amount>0 and dir is not null"


def _leg(row):
    stamp = row["trade_time_utc"] or row["trade_time"]
    # A time on the full minute is not told from a whole minute here: it is not counted as to the second.
    return Leg(row["serial"] or None, balance_chain.clock(stamp, row["trade_time_utc"] is not None),
               row["dir"] or 0, row["amount"], row["balance"] if row["dir"] else None, row["currency"],
               row["counter"], bool(stamp.second or stamp.microsecond))


def _coinciding(case_id):
    """``{(left, right): records}``: the pairs of ledger keys that state a leg alike.

    Two passes over the case's own records and no join of the case with
    itself: the first keeps a hash of each leg that two keys state, the
    second reads those legs. No pair of keys is compared otherwise.
    """
    from . import db
    pairs = Counter()
    for row in db.q_raw(f"""with own as not materialized (select * from ({_OWN}) where {_COUNTED}),
            twice as (select hash({_LEG}) h from own group by h having min(k)<>max(k))
        select ks,count(*) shared from (
            select list(distinct k order by k) ks from own where hash({_LEG}) in (select h from twice)
            group by {_LEG} having count(distinct k)>1)
        group by ks""", [case_id]):
        if len(row["ks"]) <= PAIR_FAN:
            for position, left in enumerate(row["ks"]):
                for right in row["ks"][position + 1:]:
                    pairs[(left, right)] += row["shared"]
    return pairs


def _joined(case_id):
    """``({member: (ledger, basis)}, {(left, right): (verdict, records, detail)})``: the keys two exports
    prove one ledger, and every coinciding pair with ``same`` or the reason no rule joins it."""
    from . import db
    pairs = _coinciding(case_id)
    if not pairs:
        return {}, {}
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for left, right in pairs:
        parent[find(left)] = find(right)
    keys = sorted(parent)
    parts = {root: number for number, root in enumerate(sorted({find(key) for key in keys}))}
    cards = {row["own_card"] for row in db.q_raw(
        "select distinct own_card from flow_source_cards where case_id=? and own_card in (select unnest(?::varchar[]))",
        [case_id, keys])}
    paying = {(row["payer_account"], row["payee_account"]) for row in db.q_raw(
        """select distinct payer_account,payee_account from effective_flows where case_id=?
             and payer_account in (select unnest(?::varchar[])) and payee_account in (select unnest(?::varchar[]))
             and payer_account<>payee_account""", [case_id, keys, keys])}
    # A number written, in one direction, on legs that differ is a batch number and tells no leg: on a third
    # ledger, or on the counterparty's own, where one number pays two parties. Where that ledger states no
    # balance, two counterparties are two legs.
    batches = {row["serial"] for row in db.q_raw(f"""with own as not materialized ({_OWN}),
            mine as (select distinct serial from own where serial<>'' and k in (select unnest(?::varchar[])))
        select serial from own where dir is not null and serial in (select serial from mine)
        group by serial,dir having count(distinct (trade_time,amount,balance))>1
            or (count(*) filter (where balance is null)>0 and count(distinct counter)>1)""", [case_id, keys])}
    found, held = {}, {}

    def settle(legs, names, compared):
        """One component of coinciding keys: its classes into ``found``, each of its pairs into ``held``."""
        def apart(left, right):
            """Why the case keeps two keys apart whatever their exports show, or None."""
            if len(names.get(left, set()) | names.get(right, set())) > 1:
                return "names_differ"
            if (left, right) in paying or (right, left) in paying:
                return "members_transact"
            return None

        verdicts = {}
        for left, right in compared:
            verdict = copies(legs.get(left, ()), legs.get(right, ()))
            reason = verdict.reason
            if verdict.status == "same":
                shared = Counter(legs[left]) & Counter(legs[right])
                reason = "serial_not_unique" if {leg.serial for leg in shared} & batches else apart(left, right)
            verdicts[(left, right)] = (reason, verdict.shared or pairs[(left, right)], verdict.detail)
            if reason is None:
                classed[find_class(left)] = find_class(right)
        classes = {}
        for key in legs:
            classes.setdefault(find_class(key), set()).add(key)
        for members in classes.values():
            if len(members) < 2:
                continue
            # A class holds only what every pair of its members allows: a pair whose exports do not
            # post as one ledger, or that the case keeps apart, dissolves it.
            clash = next((reason for left in members for right in members if left < right
                          for reason in [verdicts.get((left, right), (apart(left, right),))[0]]
                          if reason in CLASHES), None)
            inside = [pair for pair, verdict in verdicts.items() if verdict[0] is None and pair[0] in members]
            if clash:
                for pair in inside:
                    verdicts[pair] = ("class_" + clash, *verdicts[pair][1:])
                continue
            ledger = min(members - cards or members)
            records = sum(verdicts[pair][1] for pair in inside)
            for member in members - {ledger}:
                found[member] = (ledger, f"与 {ledger} 的明细是同一本账的两份导出：共同时段内 {records} 笔的时刻、方向、"
                                         "金额、余额、对方逐笔相同（写了流水号的流水号也相同），其余各行接得上同一条余额链（规则）")
        held.update({pair: (verdict[0] or "same", *verdict[1:]) for pair, verdict in verdicts.items()})

    classed = {}

    def find_class(key):
        while classed.setdefault(key, key) != key:
            classed[key] = key = classed[classed[key]]
        return key

    compared = {}
    for pair in pairs:
        compared.setdefault(parts[find(pair[0])], []).append(pair)
    # One pass reads the records of every coinciding key, a component at a time.
    with db.raw_rows(f"""select o.*,c.part from ({_OWN}) o
            join (select unnest(?::varchar[]) k,unnest(?::integer[]) part) c using (k)
            where o.trade_time is not null order by c.part""",
                     [case_id, keys, [parts[find(key)] for key in keys]]) as rows:
        part, legs, names = None, {}, {}
        for row in rows:
            if row["part"] != part:
                if legs:
                    settle(legs, names, compared[part])
                part, legs, names = row["part"], {}, {}
            legs.setdefault(row["k"], []).append(_leg(row))
            if row["own_name"]:
                names.setdefault(row["k"], set()).add(row["own_name"])
        if legs:
            settle(legs, names, compared[part])
    return found, held


def _leg_folds(case_id):
    """``{flow: (leg, held)}``: records of one ledger that state one leg more than once.

    One serial, instant, direction, amount, currency and balance on one
    ledger is one leg where the balance is a running one: it holds no second
    posting. Only groups whose records differ in the own key as written (two
    exports of the ledger) or in the counterparty as written (one export
    naming the card, the other the account) are read here; rows equal in both
    stay with the import's own reading of repeats. A group counts once
    (``held`` None) only where the originals show one posting:

    - no table states it twice: an export that holds two such rows shows two
      postings, as under one batch number (``leg_repeats_in_source``);
    - the ledger runs through it once: a record of the latest earlier
      instant, or of the same one, left the balance this leg starts from; at
      the ledger's first instant, a record of the next one starts from the
      balance it left (``leg_no_prior_balance``). A column that prints the
      total after several postings of one instant, or that is no running
      balance, fails that.
    """
    from . import db
    mapped = f"""select o.* replace(coalesce(l.ledger,o.k) as k) from ({_OWN}) o
        left join ledger_identities l on l.case_id=? and l.member=o.k"""
    posting = "k,serial,trade_time,trade_time_utc,amount,currency,balance,dir"
    groups = db.q_raw(f"""with own as not materialized (select * from ({mapped}) where trade_time is not null),
            twice as (select hash({posting}) h from own where {_COUNTED} group by h having count(*)>1),
            legs as (select {posting},list(id order by id) ids
                from own where {_COUNTED} and hash({posting}) in (select h from twice)
                group by {posting}
                having count(*)>1 and (count(distinct raw_k)>1 or count(distinct counter)>1)),
            instants as (select distinct k,currency,trade_time from own
                where (k,currency) in (select k,currency from legs)),
            placed as (select g.*,b.trade_time prior,a.trade_time next from legs g
                asof left join instants b on g.k=b.k and g.currency=b.currency and g.trade_time>b.trade_time
                asof left join instants a on g.k=a.k and g.currency=a.currency and g.trade_time<a.trade_time)
        select ids,prior is null opening,
            exists(select 1 from own o where o.k=p.k and o.currency=p.currency
                and o.balance=p.balance-p.dir*p.amount and o.trade_time in (p.prior,p.trade_time)) continues,
            exists(select 1 from own o where o.k=p.k and o.currency=p.currency and o.dir is not null
                and o.balance-o.dir*o.amount=p.balance and o.trade_time in (p.next,p.trade_time)) continued
        from placed p""", [case_id, case_id])
    if not groups:
        return {}
    tables = {}
    for row in db.q_raw("""select fs.flow_id,fs.source_id,r.member_path from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""",
                        [case_id, [flow_id for group in groups for flow_id in group["ids"]]]):
        tables.setdefault(row["flow_id"], []).append((row["source_id"], row["member_path"]))
    found = {}
    for group in groups:
        stated = Counter(table for flow_id in group["ids"] for table in tables.get(flow_id, ()))
        held = ("leg_repeats_in_source" if max(stated.values(), default=2) > 1 else
                None if group["continues"] or group["opening"] and group["continued"] else "leg_no_prior_balance")
        found.update({flow_id: (group["ids"][0], held) for flow_id in group["ids"]})
    return found


def _store(case_id, table, columns, after):
    """Replace the case's rows of a derived table by ``{key: values}``; True when they changed."""
    from . import db
    names = [name for name, _ in columns]
    keyed = len(names) - len(next(iter(after.values()), ()))
    before = {(row[names[0]] if keyed == 1 else tuple(row[name] for name in names[:keyed])):
              tuple(row[name] for name in names[keyed:])
              for row in db.q_raw(f"select {','.join(names)} from {table} where case_id=?", [case_id])} if after else None
    if after == before or not after and not db.q_raw(f"select 1 from {table} where case_id=? limit 1", [case_id]):
        return False
    db.x(f"delete from {table} where case_id=?", [case_id])
    if after:
        rows = [[*(key if keyed > 1 else (key,)), *after[key]] for key in sorted(after)]
        db.x(f"insert into {table}(case_id,{','.join(names)}) select ?,"
             + ",".join(f"unnest(?::{kind}[])" for _, kind in columns), [case_id, *map(list, zip(*rows))])
    return True


def refresh(case_id):
    """Store the case's ledger identities, open pairs and repeated legs; True when any changed."""
    from . import db
    found, held = _joined(case_id)
    changed = _store(case_id, "ledger_identities", (("member", "varchar"), ("ledger", "varchar"), ("basis", "varchar")), found)
    changed |= _store(case_id, "ledger_identity_pairs", (
        ("left_key", "varchar"), ("right_key", "varchar"), ("verdict", "varchar"), ("shared", "bigint"),
        ("detail", "varchar")), held)
    # The repeated legs read the identities just stored: two exports repeat a leg only once they are one ledger.
    changed |= _store(case_id, "ledger_leg_folds", (("flow_id", "bigint"), ("leg", "bigint"), ("held", "varchar")),
                      _leg_folds(case_id))
    db.x("insert into ledger_identity_state(case_id,policy) values (?,?) "
         "on conflict(case_id) do update set policy=excluded.policy", [case_id, POLICY])
    return changed


def ensure_all():
    """After start, in the background: read each case written before this policy, one transaction a case.

    A case that fails keeps what it had (nothing, after an upgrade) and is
    tried again at the next start; the failure is recorded."""
    from contextlib import nullcontext

    from . import db, diagnostics
    for row in db.q_raw("""select c.id from cases c left join ledger_identity_state s on s.case_id=c.id
            where coalesce(s.policy,'')<>? and exists(select 1 from flows f where f.case_id=c.id) order by c.id""",
                        [POLICY]):
        try:
            budget = nullcontext() if getattr(db._transaction_state, "depth", 0) else db.memory_headroom("ledger_identity")
            with budget, db.import_transaction(single_thread=True):
                if db.q_raw("select 1 from cases where id=?", [row["id"]]):
                    refresh(row["id"])
        except Exception as error:  # noqa: BLE001 - the case stays as it was; the next start tries again
            diagnostics.record("ledger_identity_failed", error=error, case_id=row["id"])
