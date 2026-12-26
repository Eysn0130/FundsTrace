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
   there the originals have refuted C, and it excludes nothing.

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
from datetime import timedelta
from hashlib import sha256
import json
from typing import NamedTuple

from . import account_keys, balance_chain, counterparty, db, mirror_pairs


POLICY = "mirror-closed-side-v1"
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
    return bool(value) and not counterparty.is_placeholder(value) and not account_keys.partial_number(value)


def _wall(row, stamp):
    """A comparison-clock instant on the row's own ledger clock."""
    return mirror_pairs._clamped(stamp, row["trade_time"] - mirror_pairs._clock(row))


def _competitors(case_id, own, peer, sample, low, high, names):
    """Records of `own`'s ledger in [low, high] that could be the other booking of a transfer between
    these two accounts: the same movement, with a counterparty that is this peer or that the record
    does not show to be someone else (blank, partial, a placeholder, or another number under the peer's name).
    A move inside the own account (own_transfers) writes that account as its counterparty: someone else."""
    paying = sample["self_account"] == sample["payer_account"]
    end = "payee" if paying else "payer"
    rows = db.q_raw(f"""select id, {end}_account peer_account, raw_{end}_account raw_peer, {end}_name peer_name,
            own_transfer is not null or id in (select flow_id from own_transfers where case_id=?) inside
        from effective_flows where case_id=? and self_account=? and currency=? and amount=?
          and {"payer" if paying else "payee"}_account=self_account and trade_time between ? and ?""",
                    [case_id, case_id, own, sample["currency"], sample["amount"], low, high])
    found = set()
    for row in rows:
        elsewhere = ((row["inside"] or _written(row["peer_account"]) and _written(row["raw_peer"])
                      and row["peer_account"] != peer)
                     and not (row["peer_name"] and row["peer_name"] in names))
        if not elsewhere:
            found.add(int(row["id"]))
    return found


def _run_closed(case_id, side):
    """Whether this ledger chains by its balances from its first record of the group to its last, with
    every record it books in between. Records of one instant may stand in any order that closes."""
    first, last = min(row["trade_time"] for row in side), max(row["trade_time"] for row in side)
    rows = db.q_raw("""select id,payer_account,payee_account,self_account,amount,balance,trade_time from effective_flows
        where case_id=? and self_account=? and currency=? and trade_time between ? and ? order by trade_time, id""",
                    [case_id, side[0]["self_account"], side[0]["currency"], first, last])
    if {row["id"] for row in side} - {row["id"] for row in rows} or any(row["balance"] is None for row in rows):
        return False
    return mirror_pairs._chain_by_time(rows)[0]


class Established:
    """The pairs already established between ledgers, by (payer account, payee account), each with the clocks
    of its two records. Built once by `established`; opaque to the caller."""

    def __init__(self, case_id, by_relation):
        self.case_id = case_id
        self._by_relation = by_relation

    def between(self, payer_account, payee_account):
        return self._by_relation.get((payer_account, payee_account), ())


def established(case_id, pairs):
    """An index of `pairs` ((flow id, flow id), in either order) for `prove(..., established=)`: the pairs this
    rebuild has established by a number, by two closed ledgers or by the user's word, never by this proof.
    One query. A pair whose two records are not one payer's and one payee's own booking is left out."""
    pairs = [(int(a), int(b)) for a, b in pairs]
    ids = sorted({flow for pair in pairs for flow in pair})
    rows = {int(row["id"]): row for row in db.q_raw("""select id, self_account, payer_account, payee_account,
            trade_time, trade_time_utc from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""",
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
        by_relation.setdefault(relation, []).append({
            "payer_id": int(paying["id"]), "payee_id": int(receiving["id"]),
            "paid": paying["trade_time"], "paid_utc": paying["trade_time_utc"],
            "received": receiving["trade_time"], "received_utc": receiving["trade_time_utc"]})
    return Established(case_id, by_relation)


def _order_refuted(case_id, payer_account, payee_account, group_ids, skew, known=None):
    """Whether a pair already established between these two ledgers books its receipt before its payment
    by more than the skew. Such a pair stands on a number, a closure or the user's word, not on C; it
    shows that these two ledgers' time columns do not run as C assumes. `known` (`Established`) gives
    those pairs; without it they are read from the stored pairs. A group folded by count pairs no two records."""
    group_ids = set(group_ids)
    if known is not None:
        rows = [row for row in known.between(payer_account, payee_account)
                if row["payer_id"] not in group_ids and row["payee_id"] not in group_ids]
    else:
        rows = db.q_raw("""select a.trade_time paid, a.trade_time_utc paid_utc, b.trade_time received, b.trade_time_utc received_utc
            from mirror_pairs m join effective_flows a on a.case_id=m.case_id and a.id=m.flow_id
            join effective_flows b on b.case_id=m.case_id and b.id=m.peer_id
            where m.case_id=? and m.flow_id<>m.peer_id and m.rule<>'mutual_group' and a.self_account=? and b.self_account=?
              and a.payer_account=? and a.payee_account=? and b.payer_account=? and b.payee_account=?
              and a.id not in (select unnest(?::bigint[])) and b.id not in (select unnest(?::bigint[]))""",
                        [case_id, payer_account, payee_account, payer_account, payee_account, payer_account,
                         payee_account, list(group_ids), list(group_ids)])
    for row in rows:
        utc = row["paid_utc"] is not None and row["received_utc"] is not None
        if (row["paid_utc"] is None) != (row["received_utc"] is None):
            continue
        paid, received = (row["paid_utc"], row["received_utc"]) if utc else (row["paid"], row["received"])
        if paid is None or received is None:
            continue
        # A whole second (or day) of doubt on each side: only a receipt surely earlier counts.
        if received + mirror_pairs.DAY < paid - skew:
            return True
        if (paid.time() != paid.time().min and received.time() != received.time().min
                and received + timedelta(seconds=1) < paid - skew):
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


def prove(case_id, group, *, horizon=HORIZON, skew=SKEW, scan=SCAN, established=None):
    """The pairs of this pending group one closed ledger proves, or why none.

    `group` is `mirror_pairs._GroupPairs`. Nothing is written. A refusal names
    the first condition that failed; `numbers` holds what was counted so far.
    `established` (from `established`) gives the pairs the refutation check (condition 4) reads; a rebuild
    passes the pairs it has established so far, since the stored ones are the previous rebuild's. Without
    it the stored pairs are read.
    """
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
    # E3 on the registered observations: both ends written whole by each record, each on its own ledger.
    for row in rows.values():
        own = "payer_account" if row["id"] in group.payer_ids else "payee_account"
        if (row["self_account"] != row[own] or payer_account == payee_account
                or any(not _written(row[key]) or row[key] != row["raw_" + key] for key in ("payer_account", "payee_account"))):
            # An end read through an identity relation (a card for an account, a name) is not written here.
            return _refused("ends_not_written", numbers)
    ids = set(rows)
    if any(ids.intersection(marked) for marked in mirror_pairs._reversals(case_id)):
        return _refused("reversal", numbers)
    if db.q_raw("""select 1 from event_members where case_id=? and flow_id in (select unnest(?::bigint[]))
                   and status in ('confirmed','conflict')
        union all select 1 from same_side_group_members where case_id=? and flow_id in (select unnest(?::bigint[]))
        limit 1""", [case_id, list(ids), case_id, list(ids)]):
        return _refused("event_or_same_side_member", numbers)

    reach = {key: mirror_pairs._reach(row, group.dated) for key, row in rows.items()}
    low, high = min(span[0] for span in reach.values()), max(span[1] for span in reach.values())
    names = {name for row in db.q_raw("""select payer_name, payee_name from effective_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, list(ids)])
             for name in row.values() if name}
    sides = (("payee", payees, payers, payee_account, payer_account), ("payer", payers, payees, payer_account, payee_account))
    alone, exceeded, closed_sides = {}, False, 0
    for name, own_rows, other_rows, own, peer in sides:
        sample = own_rows[0]
        # W5 with both ends: closed_by_time needs a record before the start and one after the end.
        start, end = _wall(sample, mirror_pairs._clamped(low, -horizon)), _wall(sample, mirror_pairs._clamped(high, horizon))
        if not balance_chain.closed_by_time(case_id, [(own, sample["currency"], start, end)])[0]:
            continue
        numbers[name + "_closed"] = 1
        closed_sides += 1
        wide = (_wall(sample, mirror_pairs._clamped(low, -scan)), _wall(sample, mirror_pairs._clamped(high, scan)))
        rivals = _competitors(case_id, own, peer, sample, *wide, names) - {row["id"] for row in own_rows}
        numbers[name + "_rivals"] = len(rivals)
        if rivals:
            continue
        # A record of the other ledger inside the group's span has its counterpart in this closed horizon.
        # All of them must be in the group, and they cannot outnumber the closed side's records.
        other = other_rows[0]
        beyond = _competitors(case_id, peer, own, other, _wall(other, low), _wall(other, high), names) - {
            row["id"] for row in other_rows}
        numbers[name + "_opposite_outside_group"] = len(beyond)
        if beyond or len(other_rows) > len(own_rows):
            exceeded = exceeded or len(other_rows) + len(beyond) > len(own_rows)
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
    run = equal and (len(alone) == 2 or _run_closed(case_id, other_rows))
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
        for row, rivals in ((payer, payees), (payee, payers)):
            if any(other["id"] not in (payer_id, payee_id)
                   and (mirror_pairs._shares(group.references, row["id"], other["id"])
                        or not mirror_pairs._numberless(other["trade_no"]) and other["trade_no"] in (row["summary"] or "")) for other in rivals):
                return "names_another"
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
    for payer_id, payee_id in pairs:
        if reason := vetoed(rows[payer_id], rows[payee_id]):
            return _refused(reason, numbers, name, scope, count)
    order = {row["id"]: index for index, row in enumerate(payers)}
    return Outcome(tuple(sorted(pairs, key=lambda pair: order[pair[0]])), None, name, numbers, scope, count)
