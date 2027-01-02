"""The frames of a time playback, counted in memory from one reading of its window.

Opening reads the window's records, the payment each was identified as, and what the window's own drawing
(main._graph) writes on every account. A frame is then the same count over the records its point has reached:
only accounts and relations whose records changed since they were last written are counted again.

The rule is the canvas's. A payment counts once, on the record funds_projection ranks first among those
reached, and the same decoders write the totals. Before the first frame the whole window is counted here and
compared with its drawing. Should they ever differ, ``frame`` answers None and the frame is read as a window is.
That check sees the window's end only, not what a moment before it states: tests/playback_frames.py compares those.
An account's name and cards stay those of the window through the playback.
"""
from bisect import bisect_right
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime
from decimal import Decimal, localcontext
import json
import logging
from threading import Lock

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from . import canvas_investigation, canvas_totals, counterparty, db, evidence_resolution, event_resolution
from . import funds_projection, source_ledger, time_precision, transaction_time

log = logging.getLogger(__name__)

_MAX_OPEN = 2
_open: OrderedDict = OrderedDict()
_open_lock = Lock()  # guards the dictionary alone; nothing is read while it is held

# What a drawing counts on an account. The rest of what it writes there stays through a playback.
_COUNTED = {way + field for way in ("in_", "out_") for field in ("cnt", "amt", "totals", "funds", "observation_count")} | {
    "currency_totals", "terminal_subtotals", "in_certainty", "out_certainty", "questions_elsewhere"}


def start(body, draw):
    """Read a window for playback: its points, and what it states as a whole."""
    playback = _playback(body, draw, again=True)
    return {**canvas_investigation.stated(playback.body, playback.summary, playback.undrawn_at(None), playback.policy),
            "timeline": [{"time": canvas_investigation._stamp(stamp)} for stamp in playback.points]}


def frame(body, draw, journal_figures):
    """One frame as JSON text, or None where it has to be read from the database.

    It states what canvas_investigation.time_projection does, without its records and time points; with a visible
    scope, that part of it as main.graph_view draws it. ``journal_figures`` is main._journal_figures, None where the
    canvas shows none of them."""
    playback = _playback(body, draw)
    if not playback.agrees:
        return None
    point = playback.point(body)
    return playback.visible(body, point, journal_figures) if body.scope == "visible" else playback.whole(body, point, journal_figures)


def forget(case_id):
    """Keep nothing of a deleted case."""
    with _open_lock:
        for key in [key for key in _open if key[0] == case_id]:
            del _open[key]


def _playback(body, draw, *, again=False):
    from . import account_identity, analysis_snapshot
    from .services import book_scope, trace_review, tracing
    if books := book_scope.active:
        books.require_projection(body.case_id, body.canvas_id)
    key = (body.case_id, body.canvas_id, body.start, body.end, body.include_undated)
    # Any write to the case or to the canvas's records retires what was read before it. So does a traced step
    # decided or left undecided: it changes neither, but marks the subtotal its record stands on.
    # The books may be compared again at the same revision: then nothing of it is confirmed.
    binding = (analysis_snapshot.revision(body.case_id), account_identity.unread(body.case_id), trace_review.canvas_membership(body.case_id, body.canvas_id),
               frozenset(item["anchor_id"] for item in tracing.pending_on_canvas(body.case_id, body.canvas_id)))
    with _open_lock:
        found = _open.get(key)
        if found is not None and found.binding == binding and not again:
            _open.move_to_end(key)
            return found
        _open.pop(key, None)
    window = body.model_copy(update={"until": None, "scope": "all", "visible_accounts": [], "visible_edges": None})
    found = _Playback(window, draw, binding)
    with _open_lock:
        _open[key] = found
        while len(_open) > _MAX_OPEN:
            _open.popitem(last=False)
    return found


def _ends(row):
    """The accounts a record stands on, and its relation where it has both.

    A move inside an account that states no way (own_transfers) has neither end: it stands on the account alone."""
    payer, payee = row["payer_account"] or None, row["payee_account"] or None
    return payer, payee or (None if payer else row["_terminal_own"]), (payer, payee) if payer and payee else None


def _text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=jsonable_encoder)


class _Tally:
    """Payments added up as funds_projection adds them: the ledger's own sums, and what evidence bounds them to."""

    __slots__ = ("meta", "bounds", "sums")

    def __init__(self):
        self.meta = {"is_total": 1, "observations": 0, "confirmed": 0, "unresolved": 0, "folded": 0, "unknown_currency": 0,
                     "unknown_amount": 0, "source_count": 0, "pending_observation_count": 0, "pending_pair_observation_count": 0}
        self.bounds, self.sums = {}, {}

    def add(self, row, observations, pending):
        """One payment, by the record that stands for it; ``pending``: it waits for a comparable clock."""
        meta, amount, currency = self.meta, row["fact_amount"], row["fact_currency"]
        confirmed = row["fact_status"] == "confirmed"
        stated = currency if currency in funds_projection._ISO_CURRENCIES else None
        known = amount is not None and amount >= 0
        meta["observations"] += observations
        if confirmed:
            meta["confirmed"] += 1
        else:
            meta["unresolved"] += observations
            meta["folded"] += observations - 1
        meta["unknown_currency"] += stated is None
        meta["unknown_amount"] += not known
        meta["source_count"] += 1
        meta["pending_observation_count"] += pending or row["fact_pair_pending"]
        meta["pending_pair_observation_count"] += row["fact_pair_pending"]
        bound = self.bounds.get(stated)
        if bound is None:
            bound = self.bounds[stated] = {"is_total": 0, "funds_currency": stated, "lower_amount": Decimal(0),
                                           "unresolved_amount": Decimal(0), "unknown_amount": 0}
        if known:
            bound["lower_amount" if confirmed else "unresolved_amount"] += amount
        else:
            bound["unknown_amount"] += 1
        total = self.sums.get(currency or "")
        if total is None:
            total = self.sums[currency or ""] = {"is_total": 0, "source_currency": currency or "", "source_count": 0,
                                                 "known_amounts": 0, "source_amount": Decimal(0)}
        total["source_count"] += 1
        if amount is not None:
            total["known_amounts"] += 1
            total["source_amount"] += amount

    @property
    def funds(self):
        return funds_projection._result(list(self.bounds.values()), meta=self.meta)

    @property
    def transactions(self):
        return funds_projection.decode_source_summary(list(self.sums.values()), meta=self.meta)


class _Playback:
    """One window: every record a frame can hold, and what its accounts and relations state beside their counts."""

    def __init__(self, body, draw, binding):
        self.body, self.binding = body, binding
        _, self.unread, _, self.anchors = binding
        from . import confirmed_totals, mirror_pairs, same_side_pairs
        # The binding holds the case's revision, which every rebuild and answer of the pairs moves.
        self.waiting = (mirror_pairs.waiting_members(body.case_id, body.canvas_id)
                        | same_side_pairs.waiting_members(body.case_id, body.canvas_id))
        # The records in question; none while the statements are still being compared, when the drawing says so.
        self.certain = confirmed_totals.Reading(body.case_id)
        self.asked = set(confirmed_totals.in_question(self.certain)) if self.certain.state == "settled" else set()
        rows, selected, mirrors, self.summary, date_only = canvas_investigation._load(body, drawing=True)
        drawn = draw(body.case_id, body.canvas_id, body)
        self.policy, self.date_only = canvas_investigation._resolution_metadata(body), date_only
        # What of the window no point holds: its clock cannot be compared with theirs. A frame, whose records are reached, has none.
        self.summary["other_clock_count"] = self._place(rows, selected, mirrors, date_only)
        self._read(rows)
        self._describe(selected, drawn)
        self.views, self.journals = OrderedDict(), {}
        self.every = _View(self, self.records)
        # What a payment written in unlike amounts still counts depends on the receipts a frame holds: each is read by itself.
        self.agrees = not funds_projection.any_covered(body.case_id, [row["id"] for row in self.records]) and self._same_as(drawn)

    # ---- one reading ----

    def _place(self, rows, selected, mirrors, date_only):
        """When each payment is first in a frame, as the window's own timeline has it."""
        by_id, stamps, unplaced, basis = {row["id"]: row for row in rows}, set(), 0, self.summary["time_basis"]
        for row in selected if basis != "mixed" else ():
            stamp = canvas_investigation._first_stamp(row, mirrors, by_id, date_only, self.body.end, basis)
            if stamp is not None:
                stamps.add(stamp)
            else:
                unplaced += row["trade_time"] is not None
        self.points = sorted(stamps)
        return unplaced

    def _read(self, rows):
        body = self.body
        source, params = canvas_totals.records(body.case_id, body.canvas_id)
        clause, bounds, _ = transaction_time.window(body.start, body.end, "f")
        condition, bounds = canvas_totals.within([clause] if clause else [], bounds, body.include_undated)
        # A window starting inside a day may hold that day's records of unknown time: no point proves them.
        midnight = transaction_time.open_start(body.start, body.start)
        possible = time_precision.day_only(body.case_id, {
            row["id"]: row["trade_time"] for row in rows
            if row.get("trade_time_utc") is None and row["trade_time"] == midnight}) if midnight is not None else set()
        self.date_only |= possible
        self.records = db.q_raw(funds_projection.cte(f"""select f.*,(true{condition}) _in_window from ({source}) f
                where (true{condition}) or f.id in (select unnest(?::bigint[]))""") + f"""
            select id,payer_account,payee_account,payer_name,payee_name,summary,trade_time,trade_time_utc,
                fact_amount,fact_currency,fact_status,fact_pending_reference,coalesce(fact_pair_pending,false) fact_pair_pending,
                coalesce(fact_time_pending,false) and fact_pending_reference is null _pending,_funds_rank,_in_window,
                coalesce(fact_event_id,'record '||coalesce(fact_rep_id,id)::varchar) _fact,
                _terminal_own,_terminal_direction,_terminal_kind
            from _funds_ranked left join (select id,_terminal_own,_terminal_direction,_terminal_kind
                from ({counterparty.terminal_records("select * from _funds_ranked")}) t) using(id) order by id""", [*bounds, *params, *bounds, sorted(possible)])
        self.undrawn = funds_projection.undrawn_records(
            body.case_id, body.canvas_id, f"select f.* from effective_visible_flows f where true{condition}", bounds)
        inside = {row["id"] for row in self.records if row["_in_window"]}
        observed = [row for row in rows if row["id"] in inside]
        # The clocks a point is compared with; it is refused where they are several.
        self.clocks = transaction_time.domains(canvas_investigation._on_one_clock(observed, observed))
        for row in [*self.records, *self.undrawn]:
            row["_reached"] = self._reached(row) if row.get("_in_window", True) else None

    def _reached(self, row):
        """When the frames first hold a record of the window: its time, or its day's end where only the day is proved.

        None where no point proves it: another clock than the points', or the day the window ends inside."""
        if row["trade_time"] is None:
            return datetime.min
        if transaction_time.basis(row) not in self.clocks:
            return None
        if row["id"] not in self.date_only:
            return transaction_time.clock(row)
        end = transaction_time.day_end(row["trade_time"])
        return None if transaction_time.open_end(self.body.end, end) == row["trade_time"] else end

    def _describe(self, selected, drawn):
        """What the drawing says beside its counts, read once for every record and account."""
        from . import analytics, counterparty_copies
        case_id, ids = self.body.case_id, [row["id"] for row in self.records]
        facts = {row["id"]: row["_fact"] for row in self.records}
        analytics.ledger_clocks(case_id, selected, orders=False)
        self.entries = {facts[row["id"]]: row["_entries"] for row in selected if row.get("_entries")}
        self.events = event_resolution.edge_entries(case_id, ids)
        self.reversals = source_ledger.reversal_suspects(case_id, ids)
        self.labels = {node["account"]: {key: value for key, value in node.items() if key not in _COUNTED}
                       for node in drawn["nodes"]}
        self.order = {(edge["source"], edge["target"]): number for number, edge in enumerate(drawn["edges"])}
        self.postings = bool(source_ledger.selected_rows(case_id, canvas_id=self.body.canvas_id))
        self.tracked = [row["flow_id"] for row in db.q_raw(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, self.body.canvas_id])]
        # The dots main._graph sets for an open question, its own or that of another row its table follows: on the
        # relation of a record, unless it bears the mark of a possible reversal, or on the subtotal it stands in.
        questions = source_ledger.open_questions(case_id, self.tracked)
        asked = {item["flow_id"] for item in questions}
        marked = asked - {item["flow_id"] for item in questions if "marked" not in item}
        asked |= source_ledger.following(case_id).intersection(map(str, self.tracked))
        self.questions = asked - marked
        self.dotted = self.anchors | asked | counterparty_copies.held_flows(case_id, self.tracked)
        self.undecided = defaultdict(set)
        if self.date_only.intersection(ids):
            for row in db.q_raw("""select m.flow_id,m.group_key from mirror_group_members m join mirror_groups g
                    on g.case_id=m.case_id and g.group_key=m.group_key and g.verdict is null
                    where m.case_id=? and m.flow_id in (select unnest(?::bigint[]))""", [case_id, ids]):
                self.undecided[row["flow_id"]].add(row["group_key"])

    def _same_as(self, drawn):
        """Whether the whole window, counted here, is its drawing: every account, relation, record, count and amount."""
        times = {"tmin", "tmax", "time_basis", "source_display_account", "target_display_account", "source_observation_notice"}

        def by(keys, items, skip=()):
            return {tuple(item[key] for key in keys): {name: value for name, value in item.items() if name not in skip} for item in items}

        nodes, edges, total, _ = self.every.count(lambda row: row["_in_window"])
        written = [{**edge, "ids": [str(flow_id) for flow_id in edge["ids"]]} for edge in drawn["edges"]]
        same = (by(("account",), nodes) == by(("account",), drawn["nodes"])
                and by(("source", "target"), edges, times) == by(("source", "target"), written, times)
                and total.funds == drawn["funds"] and total.meta["source_count"] == drawn["transaction_count"]
                and self.undrawn_at(None) == drawn["undrawn"])
        if not same:
            log.warning("canvas playback: a window counted in memory differs from its drawing; its frames are read one by one")
        return same

    # ---- frames ----

    def point(self, body):
        """The body's point on the clock the records are kept by, refused where the window's records do not share it."""
        if self.clocks - {transaction_time.point_basis(body.until)}:
            raise HTTPException(422, {"code": "time_basis_incomparable",
                                      "message": "播放时刻须与窗口内记录同为UTC或同为来源壁钟；含有区与未标时区记录的范围不能播放"})
        return transaction_time.utc_bound(body.until) if body.until.tzinfo is not None else body.until

    def whole(self, body, point, journal_figures):
        nodes, edges, total, facts = self.every.at(point)
        funds, transactions = total.funds, total.transactions
        transactions.pop("pending_pair_observation_count", None)
        bases = transaction_time.domains(members[0] for members in facts.values())
        summary = {**self.summary, "selected_count": len(facts), "funds": funds, "transactions": transactions,
                   "amount_totals": transactions["amount_totals"], "time_basis": next(iter(bases), "unknown"),
                   "time_of_day_unknown": self._time_of_day_unknown(body, facts), "other_clock_count": 0}
        found = canvas_investigation.stated(body, summary, self.undrawn_at(point), self.policy)
        edges = self._journals(body, facts, edges, funds, transactions, journal_figures, found)
        return f'{_text(found)[:-1]},"nodes":[{",".join(nodes)}],"edges":[{",".join(edges)}]}}'

    def visible(self, body, point, journal_figures):
        accounts = set(body.visible_accounts)
        relations = {(edge.source, edge.target) for edge in body.visible_edges}
        if any(end not in accounts for pair in relations for end in pair):
            raise HTTPException(422, "可见关系的两端须包含在可见账号集合中")
        if not accounts <= self.labels.keys():
            return None  # an account none of the window's records name
        key = frozenset(accounts), frozenset(relations)
        view = self.views.get(key)
        if view is None:
            view = _View(self, [row for row in self.records if (
                pair in relations if (pair := _ends(row)[2]) else not accounts.isdisjoint(_ends(row)[:2]))],
                accounts, alone=True)
            self.views[key] = view
            while len(self.views) > _MAX_OPEN:
                self.views.popitem(last=False)
        if any(bound is not None and bound.tzinfo is not None for bound in (body.start, body.end)) and not any(
                row["trade_time_utc"] is not None for row in view.records):
            return None  # nothing here states a zone: the canvas itself says whether the window can be read
        nodes, edges, total, facts = view.at(point)
        funds, transactions = total.funds, total.transactions
        found = {"case_id": str(body.case_id), "canvas_id": str(body.canvas_id), "scope": "visible", **self.policy, "ledgers_unread": self.unread,
                 "statistics_policy": funds_projection.SELECTION_POLICY, "funds": funds, "tracked_ids": self.tracked,
                 "transaction_count": transactions["cnt"],
                 "undrawn": self.undrawn_at(point, (row["id"] for members in facts.values() for row in members))}
        edges = self._journals(body, facts, edges, funds, transactions, journal_figures, found)
        if self.postings:
            found.update(nodes=[json.loads(node) for node in nodes], edges=[json.loads(edge) for edge in edges])
            return _text(source_ledger.attach_graph(body.case_id, body.canvas_id, found, body))
        return f'{_text(found)[:-1]},"nodes":[{",".join(nodes)}],"edges":[{",".join(edges)}]}}'

    def _journals(self, body, facts, edges, funds, transactions, journal_figures, found):
        """Add what the source journals say of a frame; its relations, one of which may carry a note of it."""
        if journal_figures is None:
            return edges
        observed = {row["id"] for members in facts.values() for row in members if row["payer_account"] and row["payee_account"]}
        ledger, note = journal_figures(body.case_id, observed, edges, funds, transactions, journals=self.journals)
        if ledger:
            found["ledger_summary"] = ledger
        return [_text({**json.loads(edges[0]), "source_observation_notice": note})] if note else edges

    def undrawn_at(self, point, drawn=()):
        """The tracked payments with no account to draw, reached by a point or all of the window's; ``drawn`` as
        funds_projection.undrawn_summary takes it."""
        return funds_projection.undrawn_summary([row for row in self.undrawn if point is None
                                                 or row["_reached"] is not None and row["_reached"] <= point], drawn)

    def _time_of_day_unknown(self, body, counted):
        """Payments a frame may hold only through records of unknown time: canvas_investigation._time_of_day_unknown."""
        day, days = transaction_time.open_day(body.until), transaction_time.open_days(body.end, body.until)
        edge = transaction_time.open_start(body.start, body.until)

        def possible(row):
            return row["id"] in self.date_only and transaction_time.basis(row) == "unqualified" and (
                row["trade_time"] in days and row["trade_time"] <= body.until if row["_in_window"] else row["trade_time"] == edge)

        facts = defaultdict(list)
        for row in self.records if days or edge is not None else ():
            if row["_fact"] not in counted and possible(row):
                facts[row["_fact"]].append(row)
        rows = [row for members in facts.values() for row in members]
        held = {group for members in counted.values() for row in members
                for group in self.undecided.get(row["id"], ())} if rows and self.undecided else set()
        shown = (min(members, key=lambda row: row["_funds_rank"]) for members in facts.values())
        fields = funds_projection.transaction_fields([
            {"currency": row["fact_currency"], "amount": row["fact_amount"]} for row in shown])
        return {"date": day.date().isoformat() if day is not None else None,
                "dates": sorted({row["trade_time"].date().isoformat() for row in rows}), "cnt": fields["cnt"],
                "amount_totals": fields["amount_totals"], "ids": [str(flow_id) for flow_id in sorted(row["id"] for row in rows)],
                "possible_same_count": sum(not held.isdisjoint(self.undecided.get(row["id"], ())) for row in rows),
                "source_ledger_count": source_ledger.open_count(body.case_id, body.canvas_id, body) if self.postings else 0}


class _View:
    """The records a frame chooses from, and each account and relation beside all of them that can change it.

    ``alone``: drawn as a filtered canvas, which reads a relation's times from its own records and keeps the
    ``accounts`` it was asked for even where the point has reached none of their records."""

    def __init__(self, playback, records, accounts=(), *, alone=False):
        self.playback, self.records, self.alone = playback, records, alone
        self.facts, self.waiting = defaultdict(list), defaultdict(list)
        # Ranked once: whichever records a point has reached, the first of them stands for the payment.
        for row in sorted(records, key=lambda row: row["_funds_rank"]):
            self.facts[row["_fact"]].append(row)
            if row["fact_pending_reference"] is not None:
                self.waiting[row["fact_pending_reference"]].append(row)
        touching = defaultdict(set)
        for name, members in self.facts.items():
            for key in {key for row in members for key in _ends(row)} - {None}:
                touching[key].add(name)
        self.parts = {}
        for key, names in touching.items():
            rows = [row for name in names for row in self.facts[name]]
            rows += [row for reference in {row["fact_pending_reference"] for row in rows} - {None} for row in self.waiting[reference]]
            self.parts[key] = sorted(row["_reached"] for row in rows if row["_reached"] is not None), sorted(names)
        self.accounts = [account for account in playback.labels if account in self.parts or account in accounts]
        self.kept = set(accounts)
        self.relations = sorted((key for key in self.parts if isinstance(key, tuple)),
                                key=lambda key: (playback.order.get(key, len(playback.order)), key))
        self.written = {}

    def at(self, point):
        """The accounts and relations of a frame as JSON texts, its total, and its payments."""
        def reached(row):
            return row["_reached"] is not None and row["_reached"] <= point

        def written(key, count):
            points, names = self.parts.get(key, ((), ()))
            # An item changes only when the point passes one of the records behind it.
            held = bisect_right(points, point)
            last = self.written.get(key)
            if last is None or last[0] != held:
                stated = count(key, self._reached(names, reached), reached)
                last = self.written[key] = held, None if stated is None else _text(stated)
            return last[1]

        nodes = [text for account in self.accounts if (text := written(account, self._account))]
        edges = [text for relation in self.relations if (text := written(relation, self._relation))]
        facts = self._reached(self.facts, reached)
        return nodes, edges, self._total(facts), facts

    def count(self, reached):
        """The same for any choice of records, unwritten."""
        def stated(keys, count):
            return [found for key in keys if (found := count(key, self._reached(self.parts[key][1], reached), reached)) is not None]

        facts = self._reached(self.facts, reached)
        return stated(self.accounts, self._account), stated(self.relations, self._relation), self._total(facts), facts

    def _reached(self, names, reached):
        """``{payment: its reached records, the one that stands for it first}``."""
        facts = {name: [row for row in self.facts[name] if reached(row)] for name in names}
        return {name: members for name, members in facts.items() if members}

    def _pending(self, row, reached):
        """Whether a record waits for a comparable clock: on its own, or with another reached record of its reference."""
        reference = row["fact_pending_reference"]
        return row["_pending"] or reference is not None and sum(map(reached, self.waiting[reference])) > 1

    def _total(self, facts):
        """The selection's own total; it reads its references by payment (funds_projection.from_rows)."""
        total = _Tally()
        waiting = Counter(members[0]["fact_pending_reference"] for members in facts.values())
        with localcontext() as context:
            context.prec = 50
            for members in facts.values():
                shown = members[0]
                reference = shown["fact_pending_reference"]
                total.add(shown, len(members), shown["_pending"] or reference is not None and waiting[reference] > 1)
        return total

    def _account(self, account, facts, reached):
        playback, incoming, outgoing, lines = self.playback, _Tally(), _Tally(), defaultdict(_Tally)
        received, made = [], []
        marks, waiting, present = defaultdict(list), defaultdict(list), account in self.kept

        def alone(row):
            return row["_terminal_kind"] is not None and reached(row)

        def line(row):
            return row["_terminal_kind"], row["_terminal_direction"]

        with localcontext() as context:
            context.prec = 50
            for members in facts.values():
                shown, pending = members[0], self._pending(members[0], reached)
                present = present or any(account in _ends(row)[:2] for row in members)
                if shown["payee_account"] == account:
                    incoming.add(shown, len(members), pending)
                    received.append(shown["id"])
                if shown["payer_account"] == account:
                    outgoing.add(shown, len(members), pending)
                    made.append(shown["id"])
                # The subtotals of records with no counterparty are a selection of their own, less the payments counted
                # where another record of them is drawn (funds_projection.terminals_counted_elsewhere).
                single = [row for row in members if row["_terminal_kind"] is not None]
                if single and shown["_terminal_kind"] is not None and shown["_terminal_own"] == account:
                    lines[line(single[0])].add(single[0], len(single), self._pending(single[0], alone))
                for row in single:
                    # A move inside the account with no way stated always carries the dot that opens it.
                    if row["_terminal_own"] == account and (row["_terminal_direction"] == "unknown" or str(row["id"]) in playback.dotted):
                        marks[line(row)].append(str(row["id"]))
                        if shown["_terminal_kind"] is None:
                            lines[line(row)]  # counts nothing there, and stands to carry the dot
                    if row["_terminal_own"] == account and row["id"] in playback.waiting:
                        waiting[line(row)].append(str(row["id"]))
        if not present:
            return None
        node = {**playback.labels[account], **funds_projection.directional_fields(incoming.funds, outgoing.funds)}
        node.update(funds_projection.source_directional_fields(incoming.transactions, outgoing.transactions))
        if playback.asked and not playback.asked.isdisjoint([*received, *made]):
            from . import confirmed_totals
            node.update(confirmed_totals.of_node(playback.certain, node, *(playback.asked.intersection(ids) for ids in (received, made))))
        if lines:
            node["terminal_subtotals"] = [
                {"kind": kind, "direction": way, "label": label, **lines[kind, way].transactions,
                 **({"trace_anchors": self._dots(way, marks[kind, way])} if marks[kind, way] else {}),
                 **({"pair_members": sorted(waiting[kind, way], key=int)} if waiting[kind, way] else {})}
                for (kind, way), label in counterparty.TERMINAL_LABELS.items() if (kind, way) in lines]
        return node

    def _dots(self, way, marked):
        """The records a subtotal's dot opens, a traced step nobody decided first (main._decorate_terminals)."""
        return sorted(marked, key=lambda name: (way != "unknown" and name not in self.playback.anchors, int(name)))

    def _relation(self, pair, facts, reached):
        playback, tally, own, moved, counted_on = self.playback, _Tally(), [], [], set()
        shown, observed = [], []
        with localcontext() as context:
            context.prec = 50
            for name, members in facts.items():
                kept, here = members[0], [row for row in members if _ends(row)[2] == pair]
                own += here
                if _ends(kept)[2] == pair:
                    tally.add(kept, len(members), self._pending(kept, reached))
                    observed += members
                    shown.append(canvas_investigation._display_record(
                        {**kept, "_entries": playback.entries.get(name)}, {kept["id"]: [row["id"] for row in members[1:]]}))
                elif here:
                    moved += [row["id"] for row in here]
                    counted_on.add((kept["payer_account"], kept["payee_account"]))
        if not own:
            return None
        source, target = pair
        ids = sorted(row["id"] for row in own)
        edge = {"source": source, "target": target, "summaries": sorted({row["summary"] for row in own if row["summary"]}) or None}
        if self.alone or not shown:
            # The first and last of its own records, as the database writes them.
            clocks = transaction_time.summary(own)
            edge.update(tmin=_trimmed(clocks["time_min"]), tmax=_trimmed(clocks["time_max"]),
                        time_basis="unqualified" if clocks["time_basis"] == "unknown" else clocks["time_basis"])
        else:
            clocks = canvas_investigation._clock_summary(shown, observed)
            edge.update(tmin=clocks["time_min"], tmax=clocks["time_max"], time_basis=clocks["time_basis"])
        for side, column in (("source", "payer_name"), ("target", "payee_name")):
            edge[side + "_name"], edge[side + "_names"] = evidence_resolution.reported_names({row[column] for row in own})
            if not self.alone:
                edge[side + "_display_account"] = playback.labels[edge[side]].get("display_account", edge[side])
        edge.update(ids=ids if self.alone else [str(flow_id) for flow_id in ids], funds=tally.funds, **tally.transactions)
        if moved:
            edge["counted_elsewhere"], edge["elsewhere_ids"] = len(moved), sorted(moved)
            edge["counted_on"] = [{"source": payer, "target": payee} for payer, payee in sorted(counted_on, key=str)]
        edge["currencies"] = [item["currency"] for item in edge["amount_totals"] if item["currency"]]
        if edge.get("pending_observation_count"):
            edge["funds_pending"] = True
            if edge["pending_observation_count"] > edge.get("pending_pair_observation_count", 0):
                edge["time_basis_pending"] = True
        if playback.events is not None:
            event_resolution.decorate_edge(edge, playback.events)
        if suspects := [str(flow_id) for flow_id in ids if str(flow_id) in playback.reversals]:
            edge["possible_reversal"] = {"count": len(suspects), "ids": suspects}
        if asked := [str(flow_id) for flow_id in ids if str(flow_id) in playback.questions]:
            edge["direction_question"] = {"count": len(asked), "ids": asked}
        return edge


def _trimmed(stamp):
    """A clock as the database writes it: no trailing zeros in its fraction of a second."""
    if stamp is None or "." not in stamp:
        return stamp
    return stamp.removesuffix("Z").rstrip("0").rstrip(".") + ("Z" if stamp.endswith("Z") else "")
