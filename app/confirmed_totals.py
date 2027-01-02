"""What of a sum is certain whichever way the open questions are answered, and what is still open.

Two records that may be one payment both count until the question is answered. The sum then says neither what is certain
nor what may fall away. Every reader of counts and sums (overview, case list, accounts, transactions, workbook, report,
the model's queries) takes the split from here: ``confirmed`` + ``open`` = what is counted.

*   Of the payments open pairs join, the least number they can be stays confirmed: payments no open pair joins with each
    other are different ones. Picked greedily, so ``confirmed`` is never too high. A payment in several groups falls away
    once at most.
*   A pending same-side copy can stand in for either side of a mirror. A pair of possible copies beside
    the other ledger may therefore still count as one, even in a selection that omits their common record.
*   Two books may write one payment in two amounts (``mirror_unequal``: a fee, parts, a payroll row). What falls away is
    then only what both state: of 1005.00 paid and 1000.00 received the 1000.00, for the payment left the payer whole. In
    what an account received it is the payer's row that falls away: the fee never reached the account. In number it is
    always the payer's rows, all those that one receipt covers.
*   A record held by one question may be one payment with a third for another reason (``mirror_waiting``). That is asked
    once the first is answered, and open until then.
*   One payment two books write in two currencies keeps both amounts, each in its own currency, whatever the answer: the
    amounts are confirmed, and only how many payments they are is open. The part then names no currency (None).
*   A pair with one payment outside the selection leaves its sum alone (``funds_projection.undecided_among``). An account
    names the number of its payments in question with one that is not among its own (``elsewhere``).
*   In one direction, a payment that may be one with a payment of the other direction is open; so is one beside a payment
    that names no currency.
*   A counted row whose own registered question is open (``source_ledger.open_questions``) is open where the answer
    changes the sum: whether money moved, whether the statement belongs in the ledger, its scale and its currency
    affect every selection. Direction alone affects an account's sums.
    So is a row marked as a reversal nobody could pair, with the payment it may take back (``source_ledger.may_leave_with``),
    and a row that may be one payment with a row a reversal has taken back, and one whose direction the open question of another row of its table decides (``source_ledger.directions_asked_elsewhere``).
*   While the statements of a case are being compared, or could not be, nothing is confirmed (``state``).
"""
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal, localcontext
from itertools import accumulate

from . import db
from .lazy_value import lazy_value

# Questions about a counted row that change the sum of any selection holding it; the others change an account's only.
_OF_THE_MONEY = {"status", "currency", "account", "unit"}
_NONE = frozenset()
_HELD = {}  # Last questions read for each case, by database, case and committed revision.


def state(case_id):
    """``"settled"``, or why nothing may be called confirmed: ``"pending"`` or ``"failed"``."""
    from . import account_identity
    why = account_identity.unread(int(case_id))
    return "settled" if why is None else "pending" if why == "pending" else "failed"


# What a path search says beside its amounts, in the words of the report: no comparison stands behind them, whether it
# still runs or broke off.
UNSETTLED = "各份流水的比对没有完成，笔数和金额尚未确认"


def notice(case_id):
    """``UNSETTLED`` while the case's figures are not final (the exports of one book may count twice), else ""."""
    return "" if state(case_id) == "settled" else UNSETTLED


class _OpenAmounts(dict):
    """Open currency exposures. Two booked currencies can share one global payment."""

    def __init__(self, amounts, count):
        super().__init__(amounts)
        self.global_count = count


def open_count(part):
    return part.global_count if isinstance(part, _OpenAmounts) else sum(n for n, _ in part.values())


class Questions:
    """The case's open questions between payments. ``fact_of``: the payment of every record of a payment in question.
    ``across``: pairs of payments that may be one written in two currencies."""

    unlike, across, settled_units, proposals, receipt_bounds = _NONE, {}, {}, {}, {}

    def __init__(self, case_id):
        from . import funds_projection, same_side_pairs, source_ledger
        from .services import upgrade_reread
        pairs, blocks = [], []
        for found in funds_projection.open_two_sided(case_id):
            (pairs if found[0] else blocks).extend(found[1])
        # A record that waits in another question may be one payment with this one: not asked yet, and as open.
        waiting = [((row["payer_id"],), (row["payee_id"],)) for row in db.q_raw(
            "select payer_id,payee_id from mirror_waiting where case_id=? order by payer_id,payee_id", [case_id])]
        pairs.extend(waiting)
        two_books, listed = [*pairs, *blocks], set(pairs)
        mirror_pairs, mirror_blocks = len(pairs), len(blocks)
        pending = same_side_pairs.undecided_groups(case_id)
        for group in pending:
            members = [int(value) for value in group["member_ids"]]
            if group["open_pairs"] is None:  # Too many to list: any two of its members.
                blocks.append((members, members))
            else:
                pairs += [((int(one),), (int(other),)) for one, other in group["open_pairs"]]
        # The displayed pairs are choices, not proof that two unconnected
        # endpoints must stay separate after the intervening answers.
        copy_barriers = set()
        pairs.extend(((left,), (right,)) for left, right in same_side_pairs.indirect_amount_overlaps(
            case_id, pending, separations=copy_barriers))
        questions = source_ledger.open_questions(case_id, dependencies=True)
        asked = source_ledger.asked_elsewhere(case_id, questions)
        for item in questions:
            if item["state"] == "counted":
                flow = int(item["flow_id"])
                # A direction on this row cannot settle its table's amount.
                if asked.get(flow) not in _OF_THE_MONEY or item["field"] in ("status", "currency"):
                    asked[flow] = item["field"]
        # Of a reversal nobody could pair and the payment it may take back both leave, or neither.
        for flow in source_ledger.may_leave_with(case_id, questions):
            if asked.get(flow) not in _OF_THE_MONEY:
                asked[flow] = "status"
        scoped = {flow for flow, field in asked.items() if field in ("account", "unit")}
        for flow in source_ledger.independently_booked(case_id, scoped):
            del asked[flow]
        self.fields = asked.copy()
        # A reversal of another file took one of the two back: the other counts, and leaves with it if they are one payment.
        taken = {row["flow_id"] for row in db.q_raw(
            "select flow_id from case_reversals where case_id=? and paired and flow_id is not null", [case_id])}
        for one, other in pairs:
            for back, left in ((one, other), (other, one)):
                if not taken.isdisjoint(back) and taken.isdisjoint(left):
                    asked |= dict.fromkeys(left, "status")
        # A re-read can leave a booking in place while disputing its effect.
        # Keep the source disposition, amount and prior receipt intact.
        self.carrier_stamps = {}
        asked.update(dict.fromkeys(upgrade_reread.disputed_payments(case_id, stamps=self.carrier_stamps), "status"))
        named = {flow for pair in [*pairs, *blocks] for end in pair for flow in end} | asked.keys()
        payment = _payments(case_id, named)
        same_side = [*pairs[mirror_pairs:], *blocks[mirror_blocks:]]
        # A one-to-one short receipt is counted through covered_payments. A
        # selection can include that receipt and a possible copy of the payer
        # without the original payer. Keep the two amounts on their own sides.
        paid_short = []
        if same_side and payment:
            paid_short = [(row["payer"], row["receipt"]) for row in db.q_raw("""
                with one_each as (
                    select unit, min(flow_id) filter (where side='payer') payer,
                           min(flow_id) filter (where side='payee') receipt
                    from covered_payments where case_id=? group by unit
                    having count(*)=2 and bool_and(single) and count(distinct side)=2
                       and bool_or(flow_id in (select unnest(?::bigint[]))))
                select p.id payer,r.id receipt from one_each c
                join flows p on p.id=c.payer and p.case_id=?
                join flows r on r.id=c.receipt and r.case_id=?
                where p.currency=r.currency and p.amount>r.amount""",
                [case_id, sorted(payment), case_id, case_id])]
            if paid_short:
                payment = _payments(case_id, named | {flow for pair in paid_short for flow in pair})
        # A held leg may be counted together with a receipt whose own
        # source is beyond the question. Include both for the projection,
        # without inventing another question, merge or ledger row.
        assigned = defaultdict(list)
        if asked:
            for part in db.q_raw("""select unit,flow_id,side,single,named from covered_payments where case_id=?
                    and unit in (select unit from covered_payments where case_id=? and flow_id in
                    (select unnest(?::bigint[]))) order by unit,flow_id""", [case_id, case_id, sorted(payment)]):
                assigned[part["unit"]].append(part)
            if assigned:
                payment = _payments(case_id, payment.keys() | {part["flow_id"] for group in assigned.values() for part in group})
        rows = {row["id"]: row for row in db.q_raw("""select id,coalesce(currency,'') currency,amount,trim(payer_account) payer,
                trim(payee_account) payee,case when own_transfer='unknown' then trim(self_account) end inside
            from effective_flows where case_id=? and id in (select unnest(?::bigint[])) order by id""", [case_id, sorted(payment)])}
        self.fact_of, self.money, self.beside, self.blocks, self.asked = {}, {}, defaultdict(set), [], {}
        self.ends = defaultdict(lambda: (set(), set(), set()))  # account: its payments, those it received, those it made
        for flow, row in rows.items():
            fact = self.fact_of[flow] = payment[flow]
            self.money.setdefault(fact, (row["currency"], row["amount"]))
            for account in {row["payer"], row["payee"], row["inside"]} - {None, ""}:
                every, received, made = self.ends[account]
                every.add(fact)
                if account == row["payee"]:
                    received.add(fact)
                if account == row["payer"]:
                    made.add(fact)
        self.ends = dict(self.ends)
        self.settled_units = {}
        for group in assigned.values():
            payers, receipts = (tuple(dict.fromkeys(self.fact_of[row["flow_id"]] for row in group
                                           if row["side"] == side and row["flow_id"] in self.fact_of))
                                for side in ("payer", "payee"))
            if payers and receipts:
                unit = payers, receipts, group[0]["single"], group[0]["named"]
                self.settled_units.update(dict.fromkeys((*payers, *receipts), unit))
        self.across = defaultdict(set)
        for left, right in pairs:
            one, other = self.fact_of.get(left[0]), self.fact_of.get(right[0])
            if None not in (one, other) and one != other:
                currencies = {self.money[one][0], self.money[other][0]}
                if len(currencies) == 2 and "" not in currencies and (left, right) in listed:
                    self.across[one].add(other)
                    self.across[other].add(one)
                    continue
                self.beside[one].add(other)
                self.beside[other].add(one)
        for left, right in blocks:
            sides = tuple(frozenset(self.fact_of[flow] for flow in side if flow in self.fact_of) for side in (left, right))
            if all(sides) and len(sides[0] | sides[1]) > 1:
                self.blocks.append(sides)
        # Payments two books may write in two amounts of one currency.
        self.unlike, paying = set(), defaultdict(set)
        self.covers = []  # (payer's rows, receipts each of which may be one payment with any of them)
        for ends in two_books:
            payers, receipts = ({self.fact_of[flow] for flow in end if flow in self.fact_of} for end in ends)
            facts = payers | receipts
            if len({self.money[fact] for fact in facts}) > 1 and len({self.money[fact][0] for fact in facts}) == 1:
                self.unlike |= facts
            if len(payers) == len(receipts) == 1:
                paying[min(receipts)] |= payers
            elif payers and receipts:
                self.covers.append((payers, receipts))
        self.covers += [(payers, {receipt}) for receipt, payers in sorted(paying.items())]
        self.covered = defaultdict(list)  # receipt: where it stands in ``covers``
        for number, (_, receipts) in enumerate(self.covers):
            for receipt in receipts:
                self.covered[receipt].append(number)
        # Retain each question's actual answer contract. A competing pair
        # may be chosen independently. A payment split into parts may not.
        self.proposals = {}
        if self.unlike:
            groups = defaultdict(lambda: (set(), set()))
            for row in db.q_raw("""select m.group_key,m.side,m.flow_id,
                    json_extract_string(try_cast(g.facts_json as json), '$.lead.kind') kind
                    from mirror_groups g join mirror_group_members m using (case_id,group_key)
                    where g.case_id=? and g.verdict is null and g.facts_json like '%"lead"%'""", [case_id]):
                if row["flow_id"] in self.fact_of:
                    groups[row["group_key"], row["kind"]][row["side"] == "payee"].add(self.fact_of[row["flow_id"]])
            from . import mirror_unequal
            for (_, kind), (paid, taken) in groups.items():
                if not paid or not taken or kind not in mirror_unequal.UNLIKE or paid & taken:
                    continue
                unit = (tuple(sorted(paid)), tuple(sorted(taken)), kind in mirror_unequal.ONE_TO_ONE, kind != "payroll")
                for fact in paid | taken:
                    self.proposals[fact] = unit if fact not in self.proposals else None
        if same_side:
            # Keep the two ledger sides distinct even when an accepted mirror already counts them once.
            legs, mirrors = {}, []
            for row in db.q_raw("""select f.id,coalesce(s.kept_id,f.id) leg,m.peer_id
                    from (select unnest(?::bigint[]) id) f
                    left join same_side_folds s on s.case_id=? and s.flow_id=f.id
                    left join mirror_pairs m on m.case_id=? and m.flow_id=coalesce(s.kept_id,f.id)""",
                    [sorted(self.fact_of), case_id, case_id]):
                legs[row["id"]] = row["leg"]
                if row["peer_id"] is not None and row["leg"] < row["peer_id"]:
                    mirrors.append(((row["leg"],), (row["peer_id"],)))
            for payer, receipt in paid_short:
                if payer in self.fact_of and receipt in self.fact_of:
                    mirrors.append(((payer,), (receipt,)))
                    self.unlike.update((self.fact_of[payer], self.fact_of[receipt]))
            if two_books or mirrors:
                from . import mirror_pairs as mirror_service
                standing, _ = mirror_service._standing_facts(case_id)
                apart = [pair for pair, (relation, _) in standing.items() if relation == "separate"]
                # The accepted pair itself can never fall away again.
                self.blocks.extend(_copy_mirrors(self.fact_of, self.money, legs, same_side,
                                                [*two_books, *mirrors], [*apart, *paid_short, *copy_barriers]))
        self.within = defaultdict(list)  # payment: (block, side) it stands on
        for number, sides in enumerate(self.blocks):
            for side, facts in enumerate(sides):
                for fact in facts:
                    self.within[fact].append((number, side))
        if waiting and self.unlike:
            self._waiting_capacity(waiting, two_books)
        for flow, field in asked.items():
            if flow in self.fact_of:
                self.asked[self.fact_of[flow]] = self.asked.get(self.fact_of[flow], False) or field in _OF_THE_MONEY
        self.open_facts = {*self.beside, *self.within, *self.asked, *self.across}

    def _waiting_capacity(self, waiting, two_books):
        """One-to-one alternatives delayed by an equal-amount question.

        No new answer is offered. This is a bound only. Use the actual
        directions and exclusions, and do not split a possible group payment.
        A receipt standing against two equal payers and a fee receipt
        standing against one of them can both be matched at the same time.
        """
        payers, receipts = set(), set()
        for left, right in two_books:
            if len(left) == len(right) == 1:
                if left[0] in self.fact_of and right[0] in self.fact_of:
                    payers.add(self.fact_of[left[0]])
                    receipts.add(self.fact_of[right[0]])
        waiting_ids = {self.fact_of[key] for pair in waiting for side in pair for key in side if key in self.fact_of}
        self.receipt_bounds = {}
        visited = set()
        for first in waiting_ids:
            if first in visited:
                continue
            members, pending = set(), {first}
            while pending:
                i = pending.pop()
                members.add(i)
                pending.update(self.beside.get(i, _NONE) - members)
            visited.update(members)
            if self.unlike.isdisjoint(members) or any(i in self.within or i in self.settled_units for i in members):
                continue
            p, r = members & payers, members & receipts
            if not p or not r or p & r or p | r != members:
                continue
            if any(i in self.proposals and (not self.proposals[i] or not self.proposals[i][2]) for i in members):
                continue
            if len({self.money[i][0] for i in members}) != 1 or any(not self.money[i][1] for i in members):
                continue
            if any(not self.beside[i].isdisjoint(p if i in p else r) for i in members):
                continue
            # The order of answers may matter. For the named receipt
            # minimum, a debit can disappear only once. When all candidate
            # receipts are no larger, no receipt can cover two positive
            # debits. Even a multi-receipt payment therefore has a distinct
            # witness per absorbed debit. Extra receipts cannot reduce that
            # minimum again. This bound does not authorize any new pair.
            can_split = False
            for payer in p:
                values = sorted(self.money[i][1] for i in self.beside[payer])
                paid = self.money[payer][1]
                if paid < values[-1]:
                    break
                can_split |= len(values) > 1 and paid >= values[0] + values[1]
            else:
                unit = tuple(sorted(p)), tuple(sorted(r)), True, True
                # A split still has a different gross and payer projection.
                # Never apply the one-to-one gross reduction to it.
                target = self.receipt_bounds if can_split else self.proposals
                target.update(dict.fromkeys(members, unit))

    def _meeting(self, facts, among):
        """Those of ``facts`` an open pair joins with another payment of ``among``."""
        reach = {(number, side): len(self.blocks[number][side] & among)
                 for number, side in {(number, 1 - side) for fact in facts for number, side in self.within.get(fact, ())}}
        return {fact for fact in facts if not self.beside.get(fact, _NONE).isdisjoint(among)
                or any(reach[number, 1 - side] > (fact in among and fact in self.blocks[number][1 - side])
                       for number, side in self.within.get(fact, ()))}

    def elsewhere(self, facts):
        """How many of these payments may be one with a payment that is not among them."""
        return len(self._meeting(facts, self.money.keys() - facts) | {fact for fact in facts if self.across.get(fact, _NONE) - facts})

    def open_part(self, facts, among=None, account=False, received=_NONE):
        """``{currency: (payments, amount)}`` that may fall away of the sum of ``facts``, which stands in a selection
        ``among`` (itself unless given). An unknown amount leaves the sum of its currency unknown. ``received``: those
        the account received whose sum this is. Under None: payments that may fall away while every amount stays."""
        among, by_currency, result = facts if among is None else among, defaultdict(set), {}
        for fact in facts & self.open_facts:
            by_currency[self.money[fact][0]].add(fact)
        removed = set()
        for chosen in by_currency.values():
            removed.update(fact for fact in chosen if account and fact in self.asked or self.asked.get(fact))
            removed.update(self._meeting(chosen, among - chosen))
        # A disputed receipt and its payer may already count as one. Compute
        # the effect on the selected, booked unit, not on the two raw rows.
        counts, values, replacements, joined = self._covered_losses(facts, removed, received)
        for currency, chosen in sorted(by_currency.items()):
            falling = chosen & removed
            raw = falling - replacements
            units, lost, reductions = self._pending_losses(chosen, raw, received)
            raw -= units
            number = len(raw) + counts.get(currency, 0) + lost
            amounts = [self.money[fact][1] for fact in raw] + values.get(currency, []) + reductions
            components = self._joined(chosen - falling - units)
            if raw & received and self.unlike:
                # The receipt may survive and determine the smaller named
                # amount. Its loss alone is not necessarily the lower bound.
                alone = (chosen - falling - units) & received
                for group in components:
                    alone.difference_update(group)
                amounts.extend(self._named_gaps(raw & received, alone))
            for members in components:
                least = self._least(members)
                number += max(len(members) - least, self._paid_in_parts(members) if members & self.unlike else 0)
                amounts += self._smaller(members) if members & self.unlike and not members <= received else sorted(
                    (self.money[fact][1] for fact in members), key=lambda amount: amount or 0)[least:]
            if number or amounts:
                with localcontext() as context:
                    context.prec = 50
                    amount = None if None in amounts else sum(amounts, Decimal(0))
                    if number or amount != 0:
                        result[currency] = number, amount
        # Exchange can reduce the total count only once. For a settled
        # exchange the two currency exposures already share one count.
        if fewer := self._fewer(facts - removed, by_currency, result):
            result[None] = fewer, Decimal(0)
        return _OpenAmounts(result, open_count(result) - joined) if joined else result

    def _pending_losses(self, chosen, held, received):
        """Keep a disputed receipt available when it can reduce the remaining payments.

        A vanished receipt and a receipt still present and answered "same" are
        mutually exclusive outcomes. Evaluate each isolated lead under its
        original contract. A group touching other questions stays in the
        general connected-component calculation.
        """
        used, number, losses = set(), 0, []
        if (not self.proposals and not self.receipt_bounds) or self.unlike.isdisjoint(chosen):
            return used, number, losses
        def proposal(fact):
            if fact in received and fact in self.receipt_bounds:
                return self.receipt_bounds[fact]
            return self.proposals.get(fact)

        with localcontext() as context:
            context.prec = 50
            available = (f for f in chosen & self.unlike if not self.within.get(f))
            for unit in {proposal(f) for f in available} - {None}:
                debt, credit, pairwise, named = unit
                members = chosen.intersection((*debt, *credit))
                if any(proposal(i) != unit or i in self.settled_units or self.within.get(i)
                       or self.money[i][1] is None or (self.beside.get(i, _NONE) & chosen) - members
                       for i in members):
                    continue
                p = [i for i in debt if i in members]
                r = [i for i in credit if i in members]
                if not p or not r:
                    continue
                named_only = named and members <= received
                if pairwise:
                    n, loss = self._paired_losses(p, r, held, named_only)
                else:
                    # A whole-group answer cannot cross a standing exclusion.
                    if min(len(debt), len(credit)) != 1 or any(
                            not set(r) <= self.beside.get(i, _NONE) for i in p):
                        continue
                    _, floor = self._unit_floor(p, r, False, named_only, held)
                    # Before a judgment the payer can lose its independent
                    # identity. A later accepted remainder cannot certify that
                    # payer now. Each supported receipt still counts, or at
                    # least one surviving debit if all receipts are optional.
                    supported = len(set(r) - held) or int(bool(set(p) - held))
                    n, loss = len(members) - supported, sum(self.money[i][1] for i in members) - floor
                number += n
                losses.append(loss)
                used.update(members)
        return used, number, losses

    def _paired_losses(self, payers, receipts, held, named):
        """Maximize removable count and money separately on the same eligible edges.

        Dropping a disputed payer is always as good as keeping it. Matching
        a retained receipt removes one count and the amount on the other
        side (named) or the receipt (gross). Matching an optional receipt
        instead of dropping it can remove only the remaining named gap.
        """
        from . import mirror_pairs
        optional = set((*payers, *receipts)) & held
        # For a star or a complete group, sorted assignments avoid building
        # a dense residual graph, including a dummy target for every debit.
        live_payers = set(payers) - held
        all_in = set(receipts)
        if (live_payers and min(self.money[i][1] for i in live_payers) >= max(self.money[i][1] for i in all_in)
                and all(all_in <= self.beside.get(i, _NONE) for i in live_payers)):
            retained = sorted((self.money[i][1] for i in all_in - held), reverse=True)
            paid = sorted((self.money[i][1] for i in live_payers), reverse=True)
            pairs = min(len(paid), len(retained))
            loss = sum((paid if named else retained)[:pairs], Decimal(0))
            if named:
                disputed = sorted(self.money[i][1] for i in all_in & held)
                loss += sum(value - taken for value, taken in zip(paid[pairs:], disputed))
            return len(optional) + pairs, sum((self.money[i][1] for i in optional), loss)
        adjacent = {}
        costs = {}
        for payer in live_payers:
            paid = self.money[payer][1]
            for receipt in self.beside.get(payer, _NONE) & all_in:
                amount = self.money[receipt][1]
                if paid < amount:
                    continue
                if receipt not in held:
                    adjacent.setdefault(payer, set()).add(receipt)
                loss = paid if named else amount
                if receipt in held:
                    loss -= amount
                if loss:
                    costs[payer, (1, receipt)] = -int(loss.scaleb(2))
                    costs[payer, (0, payer)] = 0  # no match for this payer
        count = len(optional) + len(mirror_pairs._kuhn(adjacent, adjacent))
        cents = sum(-costs[payer, target] for payer, target in mirror_pairs._assign(costs).items())
        return count, sum((self.money[i][1] for i in optional), Decimal(cents).scaleb(-2))

    def _named_gaps(self, held, remaining):
        """An eligible payer can still lose its residual if the held receipt survives.

        Each separate payer and each held receipt can contribute its residual
        only once. Maximize the total potential difference over compatible
        choices. The largest individual difference can block two alternatives.
        """
        links = {}
        for receipt in held & self.unlike:
            if receipt in self.settled_units or self.money[receipt][1] is None:
                continue
            payers = set()
            for where in self.covered.get(receipt, ()):
                payers.update(self.covers[where][0] & remaining)
            for payer in payers:
                if (payer not in self.settled_units and self.money[payer][0] == self.money[receipt][0]
                        and self.money[payer][1] is not None and self.money[payer][1] > self.money[receipt][1]):
                    links.setdefault(receipt, set()).add(payer)
        if not links:
            return
        from . import mirror_pairs
        # Distinct groups share no assignments. Solve each one separately.
        by_payer = defaultdict(set)
        for r, payers in links.items():
            for p in payers:
                by_payer[p].add(r)
        with localcontext() as context:
            context.prec = 50
            while links:
                todo, costs, seen = {next(iter(links))}, {}, set()
                while todo:
                    r = todo.pop()
                    if r not in links:
                        continue
                    # One private no-match choice per receipt. Negative
                    # costs in exact minor units favor the larger overall gap.
                    costs[r, (0, r)] = 0
                    for p in links.pop(r):
                        if p not in seen:
                            todo.update(by_payer[p])
                            seen.add(p)
                        costs[r, (1, p)] = int((self.money[r][1] - self.money[p][1]).scaleb(2))
                for r, (paired, p) in mirror_pairs._assign(costs).items():
                    if paired:
                        yield self.money[p][1] - self.money[r][1]

    def _covered_losses(self, facts, removed, received):
        """Count and amount lost when the originals in a booked unit can be withheld.

        Compare the same selection with and without the contested support.
        A named receipt does not include the payer-only remainder. For several
        receipts, k optional receipts cover most when they are the k largest.
        Walk those prefixes, retaining the lowest provable count independently
        of the lowest provable amount. Work is linear after sorting.
        """
        counts, values, replacements, joined = defaultdict(int), defaultdict(list), set(), 0
        with localcontext() as context:
            context.prec = 50
            for payers, receipts, single, named in {self.settled_units[f] for f in removed if f in self.settled_units}:
                paid = [f for f in payers if f in facts]
                taken = [f for f in receipts if f in facts]
                if not paid or not taken:
                    continue
                currency = self.money[paid[0]][0]
                if self.money[taken[0]][0] != currency:
                    # One exchange. Removing one exposure does not lose the
                    # payment while its other exposure stands.
                    joined += 1
                    continue
                legs = set(paid + taken)
                replacements.update(legs & removed)
                named_only = named and legs <= received
                def amount(f):
                    return self.money[f][1]

                def count(debits, count_in, total_in):
                    if not count_in:
                        return len(debits)
                    if single or named_only:
                        return count_in
                    return count_in + sum(value > total_in for value in accumulate(debits))

                debits = [amount(f) for f in paid]
                credit = sum(map(amount, taken), Decimal(0))
                gross = credit if named_only else max(sum(debits), credit)
                minimum, floor = self._unit_floor(paid, taken, single, named_only, removed)
                counts[currency] += count(debits, len(taken), credit) - minimum
                values[currency].append(gross - floor)
        return counts, values, replacements, joined

    def _unit_floor(self, paid, taken, single, named_only, removed):
        """Independent minima if the group counts together, including partial selections."""
        def amount(f):
            return self.money[f][1]

        retained = [amount(f) for f in paid if f not in removed]
        known = [amount(f) for f in taken if f not in removed]
        optional = sorted((amount(f) for f in taken if f in removed), reverse=True)
        total = sum(known, Decimal(0))
        minimum = len(retained) if not known else len(known)
        if known and not (single or named_only):
            minimum += sum(value > total for value in accumulate(retained))
        floor = total if named_only and known else max(sum(retained), total)
        if named_only and not known and optional:
            floor = min(floor, optional[-1])
        cumulative = list(accumulate(retained))
        for i, value in enumerate(optional, len(known) + 1):
            total += value
            candidate = i if single or named_only else i + len(retained) - bisect_right(cumulative, total)
            minimum = min(minimum, candidate)
        return minimum, floor

    def _fewer(self, facts, by_currency, part):
        """An exchange consumes one remaining payment on each side, never two copies.

        Each additional surviving representative could support at most one
        additional exchange. Even if different answers would preserve more
        representatives, those cannot decrease the combined payment count.
        Per-currency amounts are unaffected by a cross-currency match.
        """
        left = {fact for fact in facts if not self.across.get(fact, _NONE).isdisjoint(facts)}
        if not left:
            return 0
        # Bound by the available distinct exposures and by all currencies
        # except the largest one. The cover below bounds the actual links.
        capacity = [min(len(chosen & left), len(chosen) - part.get(currency, (0,))[0])
                    for currency, chosen in by_currency.items() if currency]
        total = sum(capacity)
        limit = min(total // 2, total - max(capacity, default=0))
        fewer = 0
        while left and fewer < limit:
            most = max(left, key=lambda fact: (len(self.across[fact] & left), -fact))
            left.discard(most)
            left = {fact for fact in left if self.across[fact] & left}
            fewer += 1
        return fewer

    def _joined(self, facts):
        """The payments open pairs join, directly or through others: the sets of two and more."""
        parent = {fact: fact for fact in facts}

        def root(fact):
            while parent[fact] != fact:
                parent[fact] = fact = parent[parent[fact]]
            return fact

        for fact in facts:
            for other in self.beside.get(fact, _NONE) & facts:
                parent[root(other)] = root(fact)
        for number in {number for fact in facts for number, _ in self.within.get(fact, ())}:
            left, right = (side & facts for side in self.blocks[number])
            if left and right and len(left | right) > 1:
                first, *rest = left | right
                for other in rest:
                    parent[root(other)] = root(first)
        sets = defaultdict(set)
        for fact in facts:
            sets[root(fact)].add(fact)
        return [members for members in sets.values() if len(members) > 1]

    def _smaller(self, members):
        """The amounts that may fall away where the two books of one payment write two: a payment both state falls away with
        what the smaller row says. So no more falls away than the rows say that touch every open pair, whichever these are."""
        ways = [self._apart(members), self._apart(members, lambda fact: -(self.money[fact][1] or 0))]
        # A waiting group can still allow a split. _waiting_capacity proves
        # the two sides are independent even after disputed rows fall away.
        # Include both covers: choosing a tied first row by its import ID can
        # otherwise lose part of a payer's guaranteed gross. This does not
        # turn a split into one-to-one pairs or settle a question.
        unit = self.receipt_bounds.get(next(iter(members)))
        if unit and all(self.receipt_bounds.get(i) is unit for i in members):
            ways.extend(members.intersection(side) for side in unit[:2])
        with localcontext() as context:
            context.prec = 50
            return min(([self.money[fact][1] for fact in members - apart] for apart in ways),
                       key=lambda amounts: (None in amounts, sum(amount or 0 for amount in amounts)))

    def _paid_in_parts(self, members):
        """How many of the payer's rows may fall away where the two books of one payment write two amounts: it is always
        those, and all that one receipt covers together, never more of them than add up to it but for a single one."""
        paid, number = set(), 0
        for place in {place for fact in members for place in self.covered.get(fact, ())}:
            payers, receipts = (facts & members for facts in self.covers[place])
            if not payers or not receipts:
                continue
            sums = list(accumulate(sorted(self.money[fact][1] or 0 for fact in payers)))
            paid |= payers
            number += sum(len(payers) if self.money[fact][1] is None else max(1, bisect_right(sums, self.money[fact][1])) for fact in receipts)
        return min(len(paid), number)

    def _least(self, members):
        """The least number of payments these can be: so many of them no open pair joins with each other."""
        return len(self._apart(members))

    def _apart(self, members, first=None):
        """Members no open pair joins with each other, picked in the order of ``first``, else the least joined before."""
        reach = {(number, side): len(self.blocks[number][side] & members)
                 for number, side in {(number, 1 - side) for fact in members for number, side in self.within.get(fact, ())}}

        def degree(fact):
            return (len(self.beside.get(fact, _NONE) & members)
                    + sum(reach[number, 1 - side] for number, side in self.within.get(fact, ())))

        chosen, near, closed = set(), set(), set()
        for fact in sorted(members, key=lambda fact: ((first or degree)(fact), fact)):
            if fact not in near and closed.isdisjoint(self.within.get(fact, ())):
                chosen.add(fact)
                near |= self.beside.get(fact, _NONE)
                closed.update((number, 1 - side) for number, side in self.within.get(fact, ()))
        return chosen


def _copy_mirrors(fact_of, money, legs, same_side, mirrors, apart):
    """Additional possible overlaps for the lower bound only. No new decisions or ledger folds.

    If A and A' may be copies and B mirrors A, accepting the copy can leave just one payment.
    The same is true when both sides have copies. A pair of competing mirrors alone cannot do this.
    Work on the source sides before projecting to counted payments. Keep large groups in blocks.
    """
    if not mirrors:
        return
    parent = {}

    def root(leg):
        while parent.setdefault(leg, leg) != leg:
            parent[leg] = leg = parent[parent[leg]]
        return leg

    def group(flows):
        by_value = defaultdict(set)
        for flow in flows:
            if flow in fact_of:
                value = money[fact_of[flow]]
                if value[0] and value[1] is not None:
                    by_value[value].add(legs[flow])
        return by_value

    # Only same-side questions connect alternatives. Never chain across a second mirror.
    for left, right in same_side:
        a, b = group(left), group(right)
        for value in a.keys() & b.keys():
            first, *rest = a[value] | b[value]
            for leg in rest:
                parent[root(leg)] = root(first)
    if not parent:
        return
    copies = defaultdict(set)
    for flow, leg in legs.items():
        copies[root(leg)].add(fact_of[flow])
    # The two statements can differ by a fee. Copies on either side must agree
    # on the amount, but the two sides of the existing mirror need only share a currency.
    def currencies(flows):
        by_unit = defaultdict(set)
        for (currency, _), members in group(flows).items():
            by_unit[currency].update(root(leg) for leg in members)
        return by_unit

    # Coalesce identical neighbourhoods in both directions. A large component
    # of copies shared by N transfers must not be materialized N times.
    reach = defaultdict(set)
    for left, right in mirrors:
        a, b = currencies(left), currencies(right)
        for unit in a.keys() & b.keys():
            one, other = frozenset(a[unit]), b[unit]
            if any(len(copies[key]) > 1 for key in one | other):
                reach[one].update(other)
    inverse = defaultdict(set)
    for left, right in reach.items():
        inverse[frozenset(right)].update(left)
    separate = defaultdict(set)
    for one, other in apart:
        if one in fact_of and other in fact_of:
            separate[fact_of[one]].add(fact_of[other])
            separate[fact_of[other]].add(fact_of[one])
    for right, left in inverse.items():
        # A standing answer forbids that specific alternative, in either direction.
        payers, receipts = (frozenset(fact for key in side for fact in copies[key]) for side in (left, right))
        by_exclusion = defaultdict(set)
        for payer in payers:
            by_exclusion[frozenset(separate.get(payer, _NONE) & receipts)].add(payer)
        for excluded, group_payers in by_exclusion.items():
            allowed = receipts - excluded
            if allowed and len(group_payers | allowed) > 1:
                yield frozenset(group_payers), allowed


def _payments(case_id, flows):
    """``{record: payment}`` for these records and every other record counted as one payment with one of them."""
    from .canvas_totals import PAYMENTS
    parent, waiting = {("flow", flow): ("flow", flow) for flow in flows}, set(flows)

    def root(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    while waiting:
        rows = db.q_raw(f"""with payments as materialized ({PAYMENTS})
            select distinct flow_id,payment from payments where payment in (
                select payment from payments where flow_id in (select unnest(?::bigint[])))""", [case_id, case_id, sorted(waiting)])
        waiting = {row["flow_id"] for row in rows if ("flow", row["flow_id"]) not in parent}
        for row in rows:
            parent[root(("flow", row["flow_id"]))] = root(("payment", row["payment"]))
    first = {}
    for _, flow in sorted(key for key in parent if key[0] == "flow"):
        first.setdefault(root(("flow", flow)), flow)
    return {flow: first[root((kind, flow))] for kind, flow in list(parent) if kind == "flow"}


def questions(case_id):
    """The open questions of the case, read once for each revision."""
    from . import analysis_snapshot
    with db.read_lock():
        key, revision = (str(db.DB_PATH), int(case_id)), analysis_snapshot.revision(case_id)
        held = _HELD.get(key)
        from .services import upgrade_reread
        if held is None or held[0] != revision or not upgrade_reread.support_is_current(held[1].carrier_stamps):
            held = _HELD[key] = revision, Questions(int(case_id))
        return held[1]


class Reading:
    """The state and the questions of a case, looked up once for one answer: every function below takes it in place of the
    case's id, and what asks for many rows or accounts hands one on. Not to be kept beyond that answer."""

    def __init__(self, case_id):
        self.case_id = int(case_id)

    @lazy_value
    def state(self):
        return state(self.case_id)

    @lazy_value
    def questions(self):
        return questions(self.case_id)


def _read(case_id):
    return case_id if isinstance(case_id, Reading) else Reading(case_id)


def split(state, counted, part, counts=None):
    """``{state, confirmed, open}`` of a counted sum (``cnt``, ``amount_totals``) and its open part.

    ``confirmed`` and ``open`` are ``{cnt, amount_totals}`` and add up to it; both None while nothing may be called
    confirmed. ``counts``: the counted payments by currency, where the reader shows them."""
    if state != "settled":
        return {"state": state, "confirmed": None, "open": None}
    with localcontext() as context:
        context.prec = 50
        sums = []
        for total in counted["amount_totals"]:
            currency, amount = total["currency"], total["amount"]
            number, less = part.get(currency or "", (0, Decimal(0)))
            sums.append({"currency": currency, "amount": None if None in (amount, less) else format(Decimal(amount) - less, ".2f"),
                         **({} if counts is None else {"count": counts.get(currency or "", 0) - number})})
        opened = [{"currency": currency, "amount": None if amount is None else format(amount, ".2f"), "count": number}
                  for currency, (number, amount) in part.items() if currency is not None]
    falling = open_count(part)
    return {"state": state, "confirmed": {"cnt": counted["cnt"] - falling, "amount_totals": sums},
            "open": {"cnt": falling, "amount_totals": opened}}


def whole_case(case_id, counted, counts=None):
    """The split of the case's own sum."""
    read = _read(case_id)
    if read.state != "settled":
        return split(read.state, counted, {})
    found = read.questions
    return split(read.state, counted, found.open_part(found.money.keys()), counts)


def among(case_id, flow_ids):
    """The payments in question that these records state."""
    read = _read(case_id)
    fact_of = read.questions.fact_of
    return {fact_of[flow] for flow in map(int, flow_ids) if flow in fact_of}


def in_question(case_id):
    """The records of payments in question: a selection that holds none of them is confirmed as counted."""
    read = _read(case_id)
    return sorted(read.questions.fact_of)


def open_among(case_id, flow_ids, within=None, account=False):
    """``(state, {currency: (payments, amount)})``: what may fall away of the sum of the payments these records state.

    ``within``: the records of the whole selection where ``flow_ids`` are one direction of it. ``account``: the sum is
    an account's own, so a row whose direction or party is asked is open too."""
    read = _read(case_id)
    if read.state != "settled":
        return read.state, {}
    return read.state, read.questions.open_part(among(read, flow_ids), None if within is None else among(read, within), account)


def of_records(case_id, flow_ids, transactions):
    """The split of the payments of these records, counted by currency as ``funds_projection.currency_transactions`` does."""
    read = _read(case_id)
    counted = {"cnt": sum(item["count"] for item in transactions),
               "amount_totals": [{"currency": item["currency"], "amount": item["amount"]} for item in transactions]}
    if read.state != "settled":
        return split(read.state, counted, {})
    return split(read.state, counted, read.questions.open_part(among(read, flow_ids)), {item["currency"]: item["count"] for item in transactions})


def selected(case_id, source_sql, params, counted, counts=None):
    """The split of the sum of the records ``source_sql`` selects, a query that has an ``id``."""
    read = _read(case_id)
    if read.state != "settled":
        return split(read.state, counted, {})
    return split(read.state, counted, read.questions.open_part(_selected(read, source_sql, params)), counts)


def _selected(case_id, source_sql, params):
    read = _read(case_id)
    known = read.questions.fact_of
    return among(read, [row["id"] for row in db.q_raw(
        f"select id from ({source_sql}) _chosen where id in (select unnest(?::bigint[]))", [*params, sorted(known)])]) if known else set()


def of_account(case_id, account, counted, incoming, outgoing):
    """An account's splits: ``{certainty, in_certainty, out_certainty, questions_elsewhere}`` beside its counted sums."""
    read = _read(case_id)
    if read.state != "settled":
        return {**{key: split(read.state, empty, {}) for key, empty in (("certainty", counted), ("in_certainty", incoming), ("out_certainty", outgoing))},
                "questions_elsewhere": 0}
    found = read.questions
    every, received, made = found.ends.get(account, (_NONE, _NONE, _NONE))
    return _of_account(read.state, found, every, received, made, counted, incoming, outgoing)


def _of_account(now, found, every, received, made, counted, incoming, outgoing):
    return {"certainty": split(now, counted, found.open_part(every, account=True, received=received)),
            "in_certainty": split(now, incoming, found.open_part(received, every, account=True, received=received)),
            "out_certainty": split(now, outgoing, found.open_part(made, every, account=True)),
            "questions_elsewhere": found.elsewhere(every)}


def of_peers(case_id, account, peers):
    """Beside what an account received from each of its counterparties and paid them (``acct``): ``in_certainty`` and
    ``out_certainty`` where a question is open among those payments, or the statements are not compared."""
    read = _read(case_id)
    found = read.questions
    _, received, made = found.ends.get(account, (_NONE, _NONE, _NONE))
    for peer in peers:
        _, taken, given = found.ends.get(peer["acct"], (_NONE, _NONE, _NONE))
        for way, facts in (("in", received & given), ("out", made & taken)):
            part = found.open_part(facts, account=True, received=facts if way == "in" else _NONE) if read.state == "settled" else {}
            if part or read.state != "settled":
                peer[f"{way}_certainty"] = split(read.state, {"cnt": peer[f"{way}_cnt"], "amount_totals": peer[f"{way}_totals"]}, part)


def of_leaf(case_id, account, source_sql, params, counted, incoming, outgoing):
    """``of_account`` for a counterparty of the canvas known by name only: ``source_sql`` selects its records."""
    read = _read(case_id)
    if read.state != "settled":
        return of_account(read, account, counted, incoming, outgoing)
    every, received, made = (_selected(read, f"select id from ({source_sql}) _leaf{where}", [*params, *own])
                             for where, own in (("", []), (" where payee_account=?", [account]), (" where payer_account=?", [account])))
    return _of_account(read.state, read.questions, every, received, made, counted, incoming, outgoing)


def open_by_account(case_id):
    """``{account: (whole, received, made)}`` as ``open_part`` gives them, for the accounts whose own sums hold an open
    part; none while nothing may be called confirmed, when an order goes by what is counted."""
    read = _read(case_id)
    if read.state != "settled":
        return {}
    found = read.questions
    parts = {account: (found.open_part(every, account=True, received=received), found.open_part(received, every, account=True, received=received),
                       found.open_part(made, every, account=True)) for account, (every, received, made) in found.ends.items()}
    return {account: part for account, part in parts.items() if any(part)}


def waiting(case_id, selections):
    """For each selection of records, how many of its payments are in question for a reason that is not in it: the
    payment's possible twin is another one, or its own row is asked. Such a payment may not be what the selection says."""
    read = _read(case_id)
    found = read.questions
    result = []
    for flow_ids in selections:
        facts = among(read, flow_ids) if found.fact_of else set()
        result.append(len(found._meeting(facts, found.money.keys() - facts) | facts & found.asked.keys()) if facts else 0)
    return result


def of_nodes(case_id, source, params, nodes):
    """Beside the sums of a drawing's accounts: ``in_certainty``, ``out_certainty`` and ``questions_elsewhere`` where an
    open question touches them. ``source``: the records the drawing counts, each payment once, on its standing record.
    While nothing may be called confirmed no account says anything: the drawing does (``ledgers_unread``)."""
    read = _read(case_id)
    if read.state != "settled":
        return
    received, made = _standing(read, source, params)
    for node in nodes if received or made else ():
        node.update(of_node(read, node, received.get(node["account"], ()), made.get(node["account"], ())))


def open_by_drawn_account(case_id, source, params):
    """``{account: (received, made)}`` as ``open_part`` gives them, for the accounts of the records ``source`` selects."""
    read = _read(case_id)
    if read.state != "settled":
        return {}
    received, made = _standing(read, source, params)
    found, result = read.questions, {}
    for account in received.keys() | made.keys():
        ways = [among(read, way.get(account, ())) for way in (received, made)]
        result[account] = tuple(found.open_part(facts, ways[0] | ways[1], account=True, received=ways[0]) for facts in ways)
    return result


def of_sides(case_id, sides, row):
    """``in_certainty`` and ``out_certainty`` of a sum an original's own report states (``in_count``, ``in_amount``, ...,
    ``currency``). ``sides``: ``(direction, record)`` of the payments in question it counts."""
    read = _read(case_id)
    currency = row["currency"] or ""
    ways = {way: among(read, [flow_id for side, flow_id in sides if side == way]) for way in ("in", "out")} if read.state == "settled" else {}
    result = {}
    for way in ("in", "out"):
        part = read.questions.open_part(ways[way], ways["in"] | ways["out"], account=True, received=ways["in"]) if ways else {}
        result[way + "_certainty"] = split(read.state, {"cnt": row[way + "_count"], "amount_totals": [
            {"currency": currency, "amount": row[way + "_amount"]}]}, {key: found for key, found in part.items() if key == currency})
    return result


def _standing(case_id, source, params):
    """The records payments in question stand on among those ``source`` selects, by the account that received and made."""
    read = _read(case_id)
    from . import funds_projection
    received, made = defaultdict(set), defaultdict(set)
    if known := in_question(read):
        # A fully covered payment vanishes from ordinary_facts. A fee
        # residual also loses the payee. Those are presentation choices.
        # Keep only selected legs for the same unit and endpoint. Even
        # when a payroll debit has no identified recipient, it can support
        # the employer’s outlay. It never proves an individual credit.
        units = read.questions.settled_units
        sql = "select id,payer_account payer,payee_account payee,false support from ordinary_facts"
        if units:
            sql += """ union all
                select o.id,o.payer_account,o.payee_account,true
                from selected_observations o join _funds_covered v
                  on o.case_id=v.case_id and coalesce(o.fact_rep_id,o.id)=v._funds_share
                where not v.exchanged and o.fact_status<>'confirmed'"""
        # Group by the first booked fact on each side. Facts in settled
        # groups are disjoint. Do not hash an entire payroll per endpoint.
        selected, covered = set(), []
        for row in db.q_raw(funds_projection.totals_cte(f"select f.* from ({source}) f where f.id in (select unnest(?::bigint[]))")
                            + sql, [*params, known]):
            flow = row["id"]
            unit = units.get(read.questions.fact_of.get(flow))
            key = (unit[0][0], unit[1][0]) if unit else None
            if row["support"]:
                if key:
                    covered.append((row, key, unit[3]))
                continue
            received[row["payee"]].add(flow)
            made[row["payer"]].add(flow)
            if unit:
                selected.add((key, row["payee"], "in"))
                selected.add((key, row["payer"], "out"))
        for row, key, named in covered:
            if named and (key, row["payee"], "in") in selected:
                received[row["payee"]].add(row["id"])
            if (key, row["payer"], "out") in selected:
                made[row["payer"]].add(row["id"])
    return received, made


def of_node(case_id, node, received, made):
    """What ``of_nodes`` adds to one account, by the records of the payments counted as received and as made."""
    read = _read(case_id)
    received, made = among(read, received), among(read, made)
    if not (every := received | made):
        return {}
    found = read.questions
    own = found.ends.get(node["account"], (every,))[0] | every
    result = {f"{way}_certainty": split("settled", {"cnt": node[f"{way}_cnt"], "amount_totals": node[f"{way}_totals"]}, part)
              for way, facts in (("in", received), ("out", made)) if (part := found.open_part(facts, every, account=True, received=received))}
    if elsewhere := len(found._meeting(every, found.money.keys() - own)):
        result["questions_elsewhere"] = elsewhere
    return result


def is_open(case_id, flow_id):
    """Whether the record states a payment in question."""
    read = _read(case_id)
    found = read.questions
    return found.fact_of.get(int(flow_id)) in found.open_facts
