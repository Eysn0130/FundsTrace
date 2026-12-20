"""Which records of two ledgers are one transfer, proved from one closed ledger.

The existing proofs need both ledgers closed and treat every pair of records
within the clock tolerance as possible, whichever was booked first. Real
ledgers of the same two accounts seldom both close, and a run of equal
payments a few seconds apart then admits thousands of pairings although each
receipt plainly follows its own payment.

This proof needs one closed ledger and reads the clocks as they run:

- W5 on one side X: its own ledger chains by its balances across the whole
  horizon around the group, with a record beyond each end, so no record of
  X is missing there.
- W3': the two bookings of one transfer are at most HORIZON apart.
- E1: both sides book the same amount and currency. E2: each side books a
  transfer once. E3: each side names the other's account, as written.
- C: the payee books a transfer no earlier than the payer books it, less SKEW (30 seconds). It applies
  only to records of one time basis that both write the second.

An axiom about the world may exclude a candidate only where its own failure would show as a
contradiction. A fact of the originals (amount, ends as written, the horizon) excludes anywhere. So C
removes an assignment only when all of this holds:

1. one ledger is closed and alone, as above;
2. both ledgers hold the same number of the group's records;
3. the other ledger chains by its balances, row by row, across the group's own span: from its first
   record of the group to its last, with whatever else it books in between (a fee beside each payment).
   That makes its n records n different bookings, so the n transfers the closed ledger proves are exactly
   these; a ledger without balances cannot show it, and the order of the clocks is not used;
4. no pair already established between these two ledgers books its receipt well before its payment:
   there the originals have refuted C, and it excludes nothing. Do not settle competing assignments by
   C alone if the proposed pairs switch between receipts strictly earlier and strictly later than payment.

Otherwise a receipt booked "before" its payment stays a candidate, and what is proved is the count.

Then every record of the other side Y has its counterpart among X's records
of the group. Those of X are all there are: within SCAN no other record of
X could be the counterpart of one of them. Where only one assignment gives
every Y record a distinct X record that is not booked before the payment
side allows, that assignment is the truth, pair by pair.

Only the clocks decide which assignments are possible. A number or a text may
veto a result; it never removes a competing assignment, because a summary can
name another payment's serial without being its receipt, and one serial can
be used again months later. So a record far from the group is left out for
how far away it is booked, never for the number it carries, and a number seen
elsewhere never excludes a candidate inside the horizon.

The proof reads registered observations only. A caller that adopts a model's
conclusion also rereads the original cells of the pair it publishes.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import re
from typing import NamedTuple

from . import account_keys, balance_chain, counterparty, db, mirror_pairs, time_precision


POLICY = "mirror-closed-side-v5"
# The widest booking delay the proof allows between the two sides of one transfer.
HORIZON = mirror_pairs.RULE_DAYS
# Any record that could compete within this range refuses the proof, closed or not.
SCAN = mirror_pairs.PENDING_DAYS
# How far a receipt's clock may run ahead of its payment's: the rules' own allowance (axiom C,
# mirror_pairs.posting_order). prove() refuses coarse clocks, so on the records it orders, forward()
# below reads as posting_order() does.
SKEW = mirror_pairs.AHEAD
MOST = mirror_pairs.GROUP_LIMIT


class Outcome(NamedTuple):
    # The proved pairs ((payer id, payee id), ...), in the payer ledger's order; empty unless proved.
    pairs: tuple
    # Why no pair is proved: a reason code; None when proved.
    reason: str | None
    # "payer" or "payee": the ledger whose closure carries the proof.
    closed_side: str | None
    # Counts for the receipt. Never a value of the originals.
    numbers: dict
    # SHA-256 of the complete competition the proof listed.
    scope_digest: str | None
    # How many transfers the group is, when that much is proved: the closed ledger's records. It can be
    # proved while which record is which is not (`pairs` empty). It never rests on the order of the clocks.
    count: int | None = None

    @property
    def proved(self):
        return self.reason is None


def _refused(reason, numbers=None, closed_side=None, scope=None, count=None):
    return Outcome((), reason, closed_side, numbers or {}, scope, count)


def _written(value):
    """An account as an original writes it whole: not blank, a placeholder or a partial number."""
    key = account_keys.spelling_key(value)
    return (bool(key) and counterparty.given(value) and not account_keys.unusable_identifier(value)
            and not account_keys.partial_number(value) and not re.fullmatch(r"[0-9]*[Xx]{2,}[0-9]*", key))


def _account_rows(case_id, groups):
    """Check E3 once per observation, never by a case-wide number-to-entity alias."""
    rows = {key: row for group in groups for key, row in group.rows.items()}
    if not rows:
        return set()
    # A card or mixed column may supply the very same text as the other
    # ledger's account. Only separate account cells support a typed row.
    cells = set()
    rejected = set()
    for item in db.q_raw("""select distinct f.flow_id, s.account_value own, c.account_value peer,
                s.key_from='account' and c.key_from='account' and s.account_column<>c.account_column explicit
            from flow_sources f
            join import_identity_cells s on s.case_id=f.case_id and s.source_id=f.source_id
                and s.record_no=f.source_row and s.side='self'
            join import_identity_cells c on c.case_id=f.case_id and c.source_id=f.source_id
                and c.record_no=f.source_row and c.side='counter'
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))""", [case_id, sorted(rows)]):
        row = rows[item["flow_id"]]
        peer = "payee" if row["self_account"] == row["payer_account"] else "payer"
        if (item["explicit"] and item["own"] == row["raw_self_account"]
                and item["peer"] == row["raw_" + peer + "_account"]):
            cells.add(row["id"])
        else:
            rejected.add(row["id"])

    # The original and the effective keys coincide for plain books. A
    # directory instead needs three independent bindings in this case,
    # including the booking ledger itself, to resolved bank accounts.
    typed = {key for key, row in rows.items() if row["resolution_policy"]}
    roles = ("self", "payer", "payee")
    eligible = {key for key in rows.keys() - typed
                if all(rows[key][side + "_account"] == rows[key]["raw_" + side + "_account"] for side in roles)}
    if typed:
        bound = {(e["flow_id"], e["role"], e["entity_id"], e["endpoint_account"])
                 for e in db.q_raw("""select e.flow_id,e.role,e.entity_id,e.endpoint_account,a.bank
                    from resolved_endpoints e join resolution_entities a
                      on a.case_id=e.case_id and a.entity_id=e.entity_id and a.account_number=e.endpoint_account
                    where e.case_id=? and e.flow_id in (select unnest(?::bigint[]))
                      and e.state='resolved' and e.reason='explicit_account' and e.card_state<>'conflict'
                      and a.kind='account' and json_extract_string(a.details_json,'$.status')='resolved'""",
                                    [case_id, sorted(typed)])
                 if counterparty.given(e["bank"])}
        eligible.update(key for key in typed & cells if all(
            (key, role, rows[key][role + "_account"], rows[key]["raw_" + role + "_account"]) in bound
            for role in roles))
    return eligible - rejected


def _wall(row, stamp):
    """A comparison-clock instant on the row's own ledger clock."""
    return mirror_pairs._clamped(stamp, row["trade_time"] - mirror_pairs._clock(row))


def _precision(case_id, rows):
    # A blank counterparty or an established pair far from this group may
    # have no nearby opposite row. Read its precision independently.
    stamps = {row["id"]: row["trade_time"] for row in rows}
    dated = mirror_pairs._Dated(time_precision.day_only(case_id, stamps))
    dated.minute = time_precision.whole_minutes(case_id, stamps)
    return dated


def _scan_windows(sample, low, high):
    """From this ledger's wall window to the two possible comparison clocks.

    Keep the ledger's own wall window for bare records too, even if a legacy
    ledger offset is outside the supported range. Never assign a zone to them.
    """
    shift = mirror_pairs._clamped
    if sample["trade_time_utc"] is None:
        return {"unqualified": (low, high),
                "utc": (shift(low, -mirror_pairs._BARE_AHEAD), shift(high, mirror_pairs._BARE_BEHIND))}
    offset = sample["trade_time"] - sample["trade_time_utc"]
    start, end = shift(low, -offset), shift(high, -offset)
    return {"utc": (start, end),
            "unqualified": (min(low, shift(start, -mirror_pairs._BARE_BEHIND)),
                            max(high, shift(end, mirror_pairs._BARE_AHEAD)))}


def _include(bounds, key, windows):
    for start, end in windows.values():
        first, last = bounds.get(key, (start, end))
        bounds[key] = min(first, start), max(last, end)


def _movements(case_id, bounds, pending, *, peers=(), foreign_only=False):
    """Index original postings, before discarding any by booked ledger or currency."""
    movements = {}
    if not bounds:
        return movements
    # Each amount needs only the union of its time ranges. An own card may
    # be written alongside a completely different account on the same row.
    ranges = {}
    for (_, _, amount), (low, high) in bounds.items():
        start, end = ranges.get(amount, (low, high))
        ranges[amount] = min(start, low), max(end, high)
    accounts = {key[0] for key in bounds}
    rows = db.q_raw(f"""with ranges as (
            select cast(unnest(?::varchar[]) as decimal(18,2)) amount,
                   unnest(?::timestamp[]) low, unnest(?::timestamp[]) high),
        wanted as (select unnest(?::varchar[]) account),
        {balance_chain._posted_claims_sql(case_id)}
        select f.id, f.self_account, f.raw_self_account, f.payer_account, f.payee_account,
            f.raw_payer_account, f.raw_payee_account, c.own_numbers, c.peer_numbers,
            f.payer_name, f.payee_name, f.currency, f.amount, f.trade_time, f.trade_time_utc,
            case when f.trade_time_utc is null then 'unqualified' else 'utc' end basis
        from {db.case_flows(case_id)} f join ranges k on f.amount=k.amount
        left join origins c on c.id=f.id
        where f.case_id=? and (f.trade_time is null or coalesce(f.trade_time_utc,f.trade_time)
              between cast(k.low as date) and k.high)
          and (f.self_account in (select raw from possible) or f.raw_self_account in (select raw from possible)
               or c.own_numbers is not null)
          and (not ? or f.currency<>'CNY')
        union all by name (select raw possible_number,account possible_book from possible)""",
        [[str(value) for value in ranges], [low for low, _ in ranges.values()], [high for _, high in ranges.values()],
         sorted(accounts | set(peers)), case_id, foreign_only])
    possible = balance_chain._possible_books(rows)
    rows = [row for row in rows if row["id"] is not None]
    defaulted = (balance_chain._defaulted_postings(case_id, rows)
                 if not foreign_only and any(key[1] != "CNY" for key in bounds) else set())
    dated = _precision(case_id, rows)

    def add(own, unit, amount, rival):
        # Empty denotes an unresolved source currency. None indexes only
        # stated non-CNY alternatives for a defaulted opposite posting.
        if unit and unit != "CNY" and (foreign_only or (own, "CNY", amount) in bounds or amount is None):
            movements.setdefault((own, None, amount), []).append(rival)
        if not foreign_only and (not unit or amount is None or (own, unit, amount) in bounds):
            movements.setdefault((own, unit, amount), []).append(rival)

    for row in rows:
        start, end = mirror_pairs._reach(row, dated) if row["trade_time"] is not None else (datetime.min, datetime.max)
        unit = "" if row["id"] in defaulted else row["currency"] or ""
        owners = balance_chain._direct_books(possible, (row["self_account"], row["raw_self_account"],
                                                        *(row["own_numbers"] or ()))) & accounts
        for mover, peer, direction in (("payer", "payee", "out"), ("payee", "payer", "in")):
            if row[mover + "_account"] != row["self_account"]:
                continue
            account, raw = row[peer + "_account"], row["raw_" + peer + "_account"]
            originals = {account, raw, *(row["peer_numbers"] or ())}
            alternatives = originals | balance_chain._direct_books(possible, originals)
            if raw != account:
                alternatives.add(None)
            for own in owners:
                # A name alone cannot spread the card to an unrelated ledger
                # when this row actually names another account and peer.
                name = row[peer + "_name"] if own == row["self_account"] else None
                for candidate in alternatives:
                    add(own, unit, row["amount"], (row["id"], row["basis"], start, end, direction, candidate, name))
    for own in accounts:
        for unit, amount, rival in pending.rivals_for(own):
            add(own, unit, amount, rival)
    return movements


def _rivals(movements, own, peer, direction, windows, units, value, names):
    peer_key = account_keys.competition_key(peer)
    for unit in units:
        for amount in (value, None):
            for key, basis, start, end, side, account, name in movements.get((own, unit, amount), ()):
                left, right = windows[basis]
                if start > right or end < left or side in ("in", "out") and side != direction:
                    continue
                if (not _written(account) or account_keys.competition_key(account) == peer_key
                        or name and name in names):
                    yield key


def _scan_books(own, sample):
    """A rival may have only the original number, including in the unposted journal."""
    return {own, sample["raw_self_account"]} - {"", None}


def _competitors(case_id, own, peer, sample, low, high, names, snapshot=None, pending=None, *, foreign=False):
    """Same movement, with the given peer or one that cannot be distinguished from it."""
    direction = "out" if sample["self_account"] == sample["payer_account"] else "in"
    windows = _scan_windows(sample, low, high)
    books = _scan_books(own, sample)
    peers = {peer, sample["raw_payee_account" if direction == "out" else "raw_payer_account"]}
    if snapshot is None:
        bounds = {}
        for account in books:
            _include(bounds, (account, sample["currency"], sample["amount"]), windows)
        movements = _movements(case_id, bounds, pending or mirror_pairs._unresolved_movements(case_id), peers=peers)
    else:
        movements = snapshot.movements
    units = (sample["currency"], "", None) if foreign else (sample["currency"], "")
    return {key for account in books for other in peers
            for key in _rivals(movements, account, other, direction, windows, units, sample["amount"], names)}


def currency_conflicts(case_id, rows, dated, pending, horizon):
    """A booked default can never break a tie between two possible original currencies.

    Query the opposite book from each *unverified* observation, not from
    the currency of the proposed pair. Explicit CNY elsewhere on that
    book does not resolve the ambiguity. Keep the ordinary CNY posting.
    """
    missing = balance_chain._defaulted_postings(case_id, rows)
    if not missing:
        return set()
    bounds, checks, peers = {}, [], set()
    for row in rows:
        if row["id"] not in missing:
            continue
        paying = row["self_account"] == row["payer_account"]
        other = row["payee_account" if paying else "payer_account"]
        low, high = mirror_pairs._reach(row, dated)
        low, high = mirror_pairs._clamped(low, -horizon), mirror_pairs._clamped(high, horizon)
        if horizon == mirror_pairs.RULE_DAYS:
            low, high = datetime.combine(low.date(), datetime.min.time()), datetime.combine(high.date(), datetime.max.time())
        windows = _scan_windows(row, _wall(row, low), _wall(row, high))
        _include(bounds, (other, row["currency"], row["amount"]), windows)
        peers.add(row["self_account"])
        checks.append((row, other, "in" if paying else "out", windows))
    movements = _movements(case_id, bounds, pending, peers=peers, foreign_only=True)
    return {row["id"] for row, other, direction, windows in checks
            if any(_rivals(movements, other, row["self_account"], direction, windows, (None,), row["amount"], ()))}


def _held(case_id, ids):
    return frozenset(int(row["flow_id"]) for row in db.q_raw("""
        select flow_id from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))
          and status in ('confirmed','conflict')
        union select flow_id from same_side_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))""",
        [case_id, ids, case_id, ids]))


class Snapshot(NamedTuple):
    """Shared inputs for these groups in one rebuild transaction."""
    case_id: int
    groups: frozenset
    scan: timedelta
    closed: dict
    reversals: tuple
    held: frozenset
    runs: dict
    movements: dict
    defaulted: set
    account_rows: set


def snapshot(case_id, groups, scan=SCAN, *, reversals=None, pending=None):
    """Read full competition once, independently of pending or selected membership.

    Use the exact per-ledger windows requested by the proof, including the shift
    from comparison time to each book's wall time. Only merge bounds outwards.
    """
    groups = frozenset(groups)
    if any(str(group.case_id) != str(case_id) for group in groups):
        raise ValueError("Groups belong to another case")
    ids = sorted({int(key) for group in groups for key in group.rows})
    pending = pending or mirror_pairs._unresolved_movements(case_id)
    if str(pending.case_id) != str(case_id):
        raise ValueError("Pending movements belong to another case")
    account_rows = _account_rows(case_id, groups)
    closed, runs = _closures(case_id, groups, HORIZON, pending, account_rows)
    if reversals is None:
        reversals = mirror_pairs._reversals(case_id)
    held = _held(case_id, ids)
    bounds = {}
    for group in groups:
        if not group.payers or not group.payees:
            continue
        windows = closure_spans(group, scan)
        for side, rows in (("payer", group.payers), ("payee", group.payees)):
            sample = rows[0]
            for account in _scan_books(sample["self_account"], sample):
                key = account, sample["currency"], sample["amount"]
                _include(bounds, key, _scan_windows(sample, *windows[side][2:]))
    defaulted = balance_chain._defaulted_postings(case_id, (r for g in groups for r in g.rows.values()))
    return Snapshot(case_id, groups, scan, closed, reversals, held, runs, _movements(case_id, bounds, pending), defaulted,
                    account_rows)


def _closures(case_id, groups, horizon, pending, account_rows):
    """Both W5 and the shorter run use the same admissible balances and other-book checks.
    Only W5 needs a posting strictly beyond each end of the proof window."""
    windows = [(group, closure_spans(group, horizon)) for group in groups if group.payers and group.payees]
    spans = {span for _, sides in windows for span in sides.values()}
    if not spans:
        return {}, {}
    ledgers = {(own, currency) for own, currency, _, _ in spans}
    closes, reach = balance_chain._window_checks(case_id, ledgers, pending=pending)
    # Also check plain third-party statements naming a directory account.
    # This is a veto only: don't change the book on which any entry posts
    # or let a number shared by two institutions select one of them.
    books = {}
    for group, _ in windows:
        for key, row in group.rows.items():
            if key in account_rows and row["resolution_policy"]:
                books.setdefault(row["raw_self_account"], set()).add(row["self_account"])
    if books:
        from . import mirror_relations
        claims = mirror_relations.ledger_claims(case_id)[1]
        claims.update({number: book for number, targets in books.items() if len(targets) == 1 for book in targets})
        check, _ = balance_chain._window_checks(case_id, ledgers, account_claims=claims, pending=pending)
        original = closes

        def closes(span, **kwargs):
            return original(span, **kwargs) and (span[0] not in scoped or check(span, **kwargs))

        scoped = set(claims.values())
    # The opposite book is already checked independently for rivals.
    # A third book naming this side is independent evidence of a gap.
    scopes = {(sides[own], sides[peer][0]) for _, sides in windows
              for own, peer in (("payer", "payee"), ("payee", "payer"))}
    closed = {(span, peer): closes(span, peer=peer) for span, peer in scopes}
    runs = {}
    for group, sides in windows:
        payer, payee = sides["payer"], sides["payee"]
        if len(group.payers) != len(group.payees) or closed[payer, payee[0]] == closed[payee, payer[0]]:
            continue
        side = group.payees if closed[payer, payee[0]] else group.payers
        ids = frozenset(row["id"] for row in side)
        start, end = min(reach(row)[0] for row in side), max(reach(row)[1] for row in side)
        runs[ids] = closes((side[0]["self_account"], side[0]["currency"], start, end), members=ids)
    return closed, runs


class Established:
    """The pairs already established between ledgers, by (payer account, payee account), each with the clocks
    of its two records. Built once by `established`; opaque to the caller."""

    def __init__(self, case_id, by_relation, dated):
        self.case_id = case_id
        self._by_relation = by_relation
        self.dated = dated

    def between(self, payer_account, payee_account):
        return self._by_relation.get((payer_account, payee_account), ())


def established(case_id, pairs):
    """An index of `pairs` ((flow id, flow id), in either order) for `prove(..., established=)`: the pairs this
    rebuild has established by a number, by two closed ledgers or by the user's word, never by this proof.
    A pair whose two records are not one payer's and one payee's own booking is left out."""
    pairs = [(int(a), int(b)) for a, b in pairs]
    ids = sorted({flow for pair in pairs for flow in pair})
    rows = {int(row["id"]): row for row in db.q_raw(f"""select id, self_account, payer_account, payee_account,
            trade_time, trade_time_utc, case when trade_time_utc is null then 'unqualified' else 'utc' end basis
        from {db.case_flows(case_id)} where case_id=? and id in (select unnest(?::bigint[]))""",
                                                     [case_id, ids])} if ids else {}
    by_relation = {}
    for first, second in pairs:
        if first not in rows or second not in rows or first == second:
            continue
        paying, receiving = rows[first], rows[second]
        if paying["self_account"] != paying["payer_account"]:
            paying, receiving = receiving, paying
        relation = (paying["payer_account"], paying["payee_account"])
        if (paying["self_account"] != paying["payer_account"] or receiving["self_account"] != receiving["payee_account"]
                or (receiving["payer_account"], receiving["payee_account"]) != relation):
            continue
        if paying["trade_time"] is not None and receiving["trade_time"] is not None:
            by_relation.setdefault(relation, []).append((paying, receiving))
    return Established(case_id, by_relation, _precision(case_id, rows.values()))


def _order_refuted(case_id, payer_account, payee_account, group_ids, skew, known=None):
    """Whether a pair already established between these two ledgers books its receipt before its payment
    by more than the skew. Such a pair stands on a number, a closure or the user's word, not on C; it
    shows that these two ledgers' time columns do not run as C assumes. `known` (`Established`) gives
    those pairs; without it they are read from the stored pairs."""
    if known is None:
        rows = db.q_raw(f"""select m.flow_id, m.peer_id from mirror_pairs m
            join {db.case_flows(case_id)} a on a.case_id=m.case_id and a.id=m.flow_id
            where m.case_id=? and m.flow_id<m.peer_id and m.rule<>'closed_side'
              and a.payer_account=? and a.payee_account=?""", [case_id, payer_account, payee_account])
        known = established(case_id, [(row["flow_id"], row["peer_id"]) for row in rows])
    for payer, payee in known.between(payer_account, payee_account):
        if payer["id"] in group_ids or payee["id"] in group_ids or payer["basis"] != payee["basis"]:
            continue
        # Only second-precision clocks admit a custom skew in a trial.
        if skew != SKEW and all(row["id"] not in known.dated and row["id"] not in known.dated.minute
                                for row in (payer, payee)):
            if mirror_pairs._clamped(mirror_pairs._clock(payee), skew) < mirror_pairs._clock(payer):
                return True
        elif mirror_pairs.posting_order(payer, payee, known.dated) == mirror_pairs.VIOLATES:
            return True
    return False


def _unique(small, large, allowed):
    """The only assignment giving each `small` record a distinct `large` one, or None."""
    graph = {a["id"]: {b["id"] for b in large if allowed(a, b)} for a in small}
    matched = mirror_pairs._kuhn(graph, graph)
    if len(matched) != len(graph):
        return None, "no_assignment"
    for left, right in matched.items():
        if len(mirror_pairs._kuhn(graph, {**graph, left: graph[left] - {right}})) == len(graph):
            return None, "assignment_open"
    return matched, None


def closure_spans(group, horizon=HORIZON):
    """{"payee"/"payer": (account, currency, start, end)}: the span each side's ledger must close over
    (W5 with both ends, condition 1 of `prove`), for a group with records on both sides."""
    reach = [mirror_pairs._reach(row, group.dated) for row in group.rows.values()]
    low, high = min(span[0] for span in reach), max(span[1] for span in reach)
    first = group.payers[0]
    spans = {}
    for name, own_rows, own in (("payee", group.payees, first["payee_account"]),
                                ("payer", group.payers, first["payer_account"])):
        sample = own_rows[0]
        spans[name] = (own, sample["currency"], _wall(sample, mirror_pairs._clamped(low, -horizon)),
                       _wall(sample, mirror_pairs._clamped(high, horizon)))
    return spans


def prove(case_id, group, *, horizon=HORIZON, skew=SKEW, scan=SCAN, established=None, snapshot=None):
    """The pairs of this pending group one closed ledger proves, or why none.

    `group` is `mirror_pairs._GroupPairs`. Nothing is written. A refusal names
    the first condition that failed; `numbers` holds what was counted so far.
    `established` (from `established`) gives the pairs the refutation check (condition 4) reads; a rebuild
    passes the pairs it has established so far, since the stored ones are the previous rebuild's. Without
    it the stored pairs are read. A snapshot is valid only for the groups and scan it covers.
    """
    if str(group.case_id) != str(case_id):
        raise ValueError("Group belongs to another case")
    if snapshot is not None and (str(snapshot.case_id) != str(case_id) or group not in snapshot.groups or scan > snapshot.scan):
        raise ValueError("Snapshot does not cover this case, group and scan")
    if established is not None and str(established.case_id) != str(case_id):
        raise ValueError("Established pairs belong to another case")
    payers, payees, rows = group.payers, group.payees, group.rows
    numbers = {"payers": len(payers), "payees": len(payees)}
    if not payers or not payees or len(rows) > MOST:
        return _refused("group_outside_limits", numbers)
    if group.unpaired or group.apart:
        return _refused("judged_or_ambiguous_accounts", numbers)
    if group.dated or group.dated.minute:
        return _refused("coarse_ledger_clocks", numbers)
    if len({mirror_pairs._rule_key(row) for row in rows.values()}) != 1:
        return _refused("several_relations", numbers)
    first = payers[0]
    payer_account, payee_account = first["payer_account"], first["payee_account"]
    # E3 needs both reciprocal numbers on the originals and the same two
    # actual ledgers (_rule_key). Neither comparison substitutes for the other.
    written = first["raw_payer_account"], first["raw_payee_account"]
    accounts = snapshot.account_rows if snapshot is not None else _account_rows(case_id, [group])
    if (payer_account == payee_account or written[0] == written[1] or not all(map(_written, written))
            or not rows.keys() <= accounts):
        return _refused("ends_not_written", numbers)
    for row in rows.values():
        own = "payer_account" if row["id"] in group.payer_ids else "payee_account"
        if (row["self_account"] != row[own] or row["raw_self_account"] != row["raw_" + own]
                or (row["raw_payer_account"], row["raw_payee_account"]) != written):
            return _refused("ends_not_written", numbers)
    ids = set(rows)
    reversals = snapshot.reversals if snapshot is not None else mirror_pairs._reversals(case_id)
    if any(ids.intersection(marked) for marked in reversals):
        return _refused("reversal", numbers)
    held = snapshot.held if snapshot is not None else _held(case_id, sorted(ids))
    if not ids.isdisjoint(held):
        return _refused("event_or_same_side_member", numbers)

    reach = {key: mirror_pairs._reach(row, group.dated) for key, row in rows.items()}
    low, high = min(span[0] for span in reach.values()), max(span[1] for span in reach.values())
    names = {row[field] for row in rows.values() for field in ("payer_name", "payee_name") if row[field]}
    sides = (("payee", payees, payers, payee_account, payer_account), ("payer", payers, payees, payer_account, payee_account))
    alone, exceeded, closed_sides = {}, False, 0
    spans = closure_spans(group, horizon)
    windows = closure_spans(group, scan)
    pending = None
    if snapshot is not None and horizon == HORIZON:
        closed, runs = snapshot.closed, snapshot.runs
    else:
        pending = mirror_pairs._unresolved_movements(case_id)
        closed, runs = _closures(case_id, [group], horizon, pending, accounts)
    defaulted = snapshot.defaulted if snapshot is not None else balance_chain._defaulted_postings(case_id, rows.values())
    for name, own_rows, other_rows, own, peer in sides:
        sample = own_rows[0]
        # W5 with both ends: closed_by_time needs a record before the start and one after the end.
        span = spans[name]
        if not closed[span, peer]:
            continue
        numbers[name + "_closed"] = 1
        closed_sides += 1
        wide = windows[name][2:]
        rivals = _competitors(case_id, own, peer, sample, *wide, names, snapshot, pending,
                              foreign=any(r["id"] in defaulted for r in other_rows)) - {r["id"] for r in own_rows}
        numbers[name + "_rivals"] = len(rivals)
        if rivals:
            continue
        # A competing booking on the open side can fall just beyond the group's
        # last record (or before its first), including one whose peer is blank.
        other = other_rows[0]
        opposite = windows["payer" if name == "payee" else "payee"][2:]
        beyond = _competitors(case_id, peer, own, other, *opposite, names, snapshot, pending,
                              foreign=any(r["id"] in defaulted for r in own_rows)) - {r["id"] for r in other_rows}
        numbers[name + "_opposite_outside_group"] = len(beyond)
        if beyond or len(other_rows) > len(own_rows):
            exceeded = exceeded or len(other_rows) > len(own_rows)
            continue
        alone[name] = own_rows, other_rows
    if not alone:
        return _refused("count_exceeds_closed_side" if exceeded else "no_closed_side_alone", numbers)
    if closed_sides == 2 and len(payers) != len(payees):
        # Two complete ledgers cannot hold different numbers of one relation's transfers: an axiom fails here.
        return _refused("closed_ledgers_disagree", numbers)
    name = "payee" if "payee" in alone else "payer"
    own_rows, other_rows = alone[name]
    # C excludes only under the four conditions of this module's head.
    equal = len(payers) == len(payees)
    run = equal and len(alone) == 2
    if equal and not run:
        other_ids = frozenset(row["id"] for row in other_rows)
        run = runs[other_ids]
    refuted = equal and run and _order_refuted(case_id, payer_account, payee_account, ids, skew, established)
    ordered = equal and run and not refuted
    numbers["both_closed"] = int(len(alone) == 2)
    numbers["open_side_run_closed"] = int(bool(run))

    def within(payer, payee):
        # W3': the two bookings are no further apart than the horizon, either way. A fact of the two
        # clocks, usable anywhere and independent of which is booked first.
        return (reach[payee["id"]][0] <= mirror_pairs._clamped(reach[payer["id"]][1], horizon)
                and reach[payee["id"]][1] >= mirror_pairs._clamped(reach[payer["id"]][0], -horizon))

    def forward(payer, payee):
        # C: the receipt's latest possible instant is not before the payment's earliest, less the skew.
        return reach[payee["id"]][1] >= mirror_pairs._clamped(reach[payer["id"]][0], -skew)

    def allowed(payer, payee):
        # Only the clocks decide what is possible. The same serial on both records changes nothing here.
        return within(payer, payee) and (not ordered or forward(payer, payee))

    small_is_payer = other_rows is payers
    oriented = lambda test: (lambda a, b: test(a, b)) if small_is_payer else (lambda a, b: test(b, a))
    matched, why = _unique(other_rows, own_rows, oriented(allowed))
    if matched is None and why == "assignment_open" and not ordered:
        # Say when the order of the clocks would have settled it, had it been usable here.
        settled, _ = _unique(other_rows, own_rows, oriented(lambda p, q: within(p, q) and forward(p, q)))
        if settled is not None:
            why = ("clock_order_needs_equal_counts" if not equal else "clock_order_needs_closed_run" if not run
                   else "clock_order_refuted")
    scope = sha256(json.dumps([POLICY, case_id, sorted(ids), name, str(low), str(high), str(horizon), str(scan), str(skew)],
                              sort_keys=True).encode()).hexdigest()
    numbers["closed_side_records"] = len(own_rows)

    def vetoed(payer, payee):
        """What contradicts these two being one transfer. It vetoes; it never chooses between assignments."""
        payer_id, payee_id = payer["id"], payee["id"]
        if (mirror_pairs._numbers_contradict(group.references, payer_id, payee_id)
                or mirror_pairs._numbers_contradict(group.orders, payer_id, payee_id)):
            return "number_conflict"
        if mirror_pairs._instruction_conflict(payer, payee):
            return "instruction_conflict"
        if not (mirror_pairs._silent(payer, payee) or mirror_pairs._shares(group.references, payer_id, payee_id)):
            return "text_gate"
        # As in the short and three-day windows, a coded summary can point to
        # another posting. Compare whole orders too when the banks label them
        # differently. Repeated text on the proposed pair points neither way.
        same_order = mirror_pairs._shares(group.orders, payer_id, payee_id)
        for row, partner, rivals in ((payer, payee, payees), (payee, payer, payers)):
            own_number = mirror_pairs._plain_serial(row)
            cell = (row["summary"] or "").strip()
            distinct_code = cell != (partner["summary"] or "").strip() and mirror_pairs._coded(cell)
            for other in rivals:
                if other["id"] in (payer_id, payee_id):
                    continue
                number = mirror_pairs._plain_serial(other)
                if (mirror_pairs._shares(group.references, row["id"], other["id"])
                        or number and (number == own_number or number in (row["summary"] or ""))):
                    return "names_another"
                if (distinct_code and cell == (other["summary"] or "").strip()
                        or not same_order and mirror_pairs._shares(group.orders, row["id"], other["id"])):
                    return "text_points_elsewhere"
        return None

    # The count: the closed ledger's records are the transfers, provided the horizon alone leaves a
    # complete assignment in which no pair is contradicted. The order of the clocks plays no part.
    clean = oriented(lambda p, q: within(p, q) and vetoed(p, q) is None)
    graph = {a["id"]: {b["id"] for b in own_rows if clean(a, b)} for a in other_rows}
    count = len(own_rows) if len(mirror_pairs._kuhn(graph, graph)) == len(graph) else None
    numbers["count_proved"] = int(count is not None)
    if matched is None:
        return _refused(why, numbers, name, scope, count)
    pairs = [(a, b) if small_is_payer else (b, a) for a, b in matched.items()]
    if ordered and len(pairs) > 1:
        # A late receipt can take the place of another transfer's early receipt.
        # A change of sign is a veto on using C, never a reason to choose a pair.
        early = any(reach[q][1] < reach[p][0] for p, q in pairs)
        late = any(reach[p][1] < reach[q][0] for p, q in pairs)
        if early and late and _unique(other_rows, own_rows, oriented(within))[0] is None:
            return _refused("clock_order_inconsistent", numbers, name, scope, count)
    for payer_id, payee_id in pairs:
        if reason := vetoed(rows[payer_id], rows[payee_id]):
            return _refused(reason, numbers, name, scope, count)
    order = {row["id"]: index for index, row in enumerate(payers)}
    return Outcome(tuple(sorted(pairs, key=lambda pair: order[pair[0]])), None, name, numbers, scope, count)
