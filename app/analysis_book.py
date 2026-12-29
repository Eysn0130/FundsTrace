"""The full-case analysis reader. One case, one committed interpretation.

DuckDB selects the facts. Rust holds the narrow columns, postings, and search
indices until this request returns. Only the sparse folds and displayed results
need full Python dictionaries. Neither a second connection nor a persistent
cache owns any fact.
"""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, localcontext

from . import db, funds_projection, native, scoped_flows, source_ledger, time_precision, transaction_time
from .money import CENT, money_cents, money_decimal

_REQUEST = ContextVar("analysis_book", default=())
_EPOCH = datetime(1970, 1, 1)
_DAY = timedelta(days=1)
_COLUMNS = """id, payer_account, payee_account, self_account, payer_name, payee_name,
    cast(cast(amount as decimal(20,2))*100 as bigint), currency, epoch_us(trade_time), epoch_us(trade_time_utc)"""


@contextmanager
def capture(algorithms):
    """Only a whole-case analysis asks for a compact book. Canvas selections
    and callers explicitly asking for source rows retain their row interface."""
    token = _REQUEST.set(tuple(algorithms) if native.core else ())
    try:
        yield
    finally:
        _REQUEST.reset(token)


def requested():
    return _REQUEST.get()


def _amount(cents):
    return Decimal(f"{cents}e-2")


def _cents(amount):
    return None if amount is None else money_cents(amount)


def _values(groups):
    """Decode native integer measures using the same evidence policy as the row reader."""
    meta = dict(is_total=1, observations=0, confirmed=0, unresolved=0, folded=0,
                unknown_currency=0, unknown_amount=0)
    amounts, summary = {}, {}
    seen = pending = 0
    with localcontext() as context:
        context.prec = 50
        for unit, values in groups:
            n, cents, missing, held, observations, confirmed, folded, unknown, lower, possible, _, _ = values
            seen += n
            pending += held
            prior = amounts.get(unit, 0)
            amounts[unit] = None if missing or prior is None else prior + cents
            currency = unit if unit in funds_projection._ISO_CURRENCIES else None
            part = summary.setdefault(currency, dict(is_total=0, funds_currency=currency,
                                      lower_amount=Decimal(0), unresolved_amount=Decimal(0), unknown_amount=0))
            part["lower_amount"] += _amount(lower)
            part["unresolved_amount"] += _amount(possible)
            part["unknown_amount"] += unknown
            meta["observations"] += observations
            meta["confirmed"] += confirmed
            meta["unresolved"] += n - confirmed + folded
            meta["folded"] += folded
            meta["unknown_currency"] += int(currency is None)
            meta["unknown_amount"] += unknown
        payments = [{"currency": key, "amount": None if value is None else format(_amount(value), ".2f")}
                    for key, value in sorted(amounts.items())]
    total = ("0.00" if not seen else payments[0]["amount"]
             if len(payments) == 1 and payments[0]["currency"] else None)
    fields = {"cnt": seen, "total": total, "amount_totals": payments}
    if pending:
        fields["pending_observation_count"] = pending
    return funds_projection._result([meta, *summary.values()]), fields


def _page(size, items):
    for begin in range(0, len(items), size):
        yield items[begin:begin + size]


def _hold(fact):
    return bool(fact.get("fact_time_pending") or fact.get("fact_pair_pending"))


def _decisions(case_id, decisions):
    """Check the special rows with the canonical contract before packing them."""
    pending = []
    def canonical():
        for key, fact in decisions.items():
            if fact is None:
                continue
            pending.append((key, _cents(fact["fact_amount"]), fact["fact_currency"], fact["observation_count"],
                            fact["fact_status"] == "confirmed", _hold(fact)))
            yield {**fact, "case_id": case_id, "amount": fact["fact_amount"], "currency": fact["fact_currency"]}
    for _ in funds_projection._canonical_facts(canonical()):
        pass
    return native.core.AnalysisBook([key for key, value in decisions.items() if value is None], pending)


class Book:
    def __init__(self, case_id, decisions, page_size):
        from . import analytics
        self.case_id = case_id
        self.core = _decisions(case_id, decisions)
        self.hidden = {k for k, value in decisions.items() if value is None}
        self.decisions = {key: value for key, value in decisions.items() if value}
        decisions.clear()
        self.page_size = page_size
        self.effective_entries = 0
        self._subjects = {}
        self._pending = None
        self.payment_clocks = {}
        # Register the complete observation groups *before* dropping a
        # duplicate from statistics. Each member contributes its own clock
        # and account during the same pass as the representative.
        grouped = [{"id": key, **fact} for key, fact in self.decisions.items() if fact["observation_count"] > 1]
        if grouped:
            members = analytics._fact_members(case_id, grouped, batch=65_536)
            for part in _page(8192, list(members.items())):
                self.core.include([(int(key), list(map(int, entries))) for key, entries in part])
            from .services import wallet_links
            self.payment_clocks = wallet_links.payment_clocks(case_id, members)
            if self.payment_clocks:
                self.core.payment_clocks(list(self.payment_clocks.items()))
            del members
        del grouped
        # Narrow fixed columns, bounded pages. The engine has to apply
        # every card, endpoint and alias relation for each ID stretch.
        # A 2 GiB connection need not repeat all those joins 13 times
        # for a 1.6M case. Wide records still use the original page size.
        limit = db.memory_bytes(db.q_raw("select current_setting('memory_limit') cap")[0]["cap"])
        rows = max(1, min(2_000_000, limit // 1024))
        # A single stretch needs no row-number sort. Use the physical
        # denominator, including exclusions, in the same read snapshot.
        bounds, = db.q_raw("""select min(id) first_id,max(id) last_id,count(*) n
            from flows where case_id=?""", [case_id])
        sections = [bounds] if bounds["n"] else []
        if bounds["n"] > rows:
            sections = db.q_raw("""select min(id) first_id,max(id) last_id,count(*) n from (
                    select id,row_number() over (order by id) place from flows where case_id=?)
                    group by (place-1)//? order by first_id""", [case_id, rows])
        for stretch in sections:
            with db.raw_rows(f"""select {_COLUMNS} from {db.case_flows(case_id)}
                    where case_id=? and id between ? and ?""",
                    [case_id, stretch["first_id"], stretch["last_id"]], batches=True) as stream:
                for batch in stream:
                    self.core.extend(batch)
                    self.effective_entries += len(batch)
        # Take both the physical count and non-financial exclusions
        # within the fact read. A later append cannot change this denominator.
        self.excluded = (sum(s["n"] for s in sections) - self.effective_entries
                         - source_ledger.nonpositive_count(self.case_id))
        dated = []
        midnight = {}
        for begin in range(0, len(self.core), page_size):
            midnight.update((key, _EPOCH + timedelta(microseconds=at)) for key, at in self.core.midnights(begin, page_size))
            if len(midnight) >= time_precision.CHUNK:
                dated.extend(time_precision.day_only(case_id, midnight))
                midnight.clear()
        midnight.update((key, _EPOCH + timedelta(microseconds=at)) for key, at in self.core.hidden_midnights())
        if midnight:
            dated.extend(time_precision.day_only(case_id, midnight))
        self.core.seal(dated)
        if "paths" in requested():
            self._path_relations()
        if any(name in requested() for name in ("cycles", "fast_flows", "paths")):
            from . import member_chain
            with member_chain.one_read(case_id, limit):
                self._posting_orders()
        self.account_count, self.parts = self.core.counts()
        self.funds, self.fields = _values((unit, counts) for unit, _, counts in self.parts)
        self.ordering = "unknown" if len({utc for _, utc, _ in self.parts}) > 1 else "within_basis"

    def _read(self, ids):
        from . import analytics
        found, entries, texts = {}, {}, {}
        members = {str(key): [str(k) for k, _ in group] for key, group in self.core.postings(ids)}
        wanted = set(ids)
        needed = {int(k) for keys in members.values() for k in keys}
        for page in _page(self.page_size, sorted(wanted | needed)):
            narrow = len(page) <= 1024
            source = scoped_flows.among(self.case_id, page) if narrow else db.case_flows(self.case_id)
            for record in db.q_raw(f"""select {','.join(analytics._ROW_COLUMNS)} from {source}
                    where case_id=? and id in (select unnest(?::bigint[]))""", [self.case_id, page]):
                key = record["id"]
                if key in wanted:
                    found[key] = analytics._fact_row(record, self.decisions.get(key), {}, texts)
                if key in needed:
                    entry = {name: record[name] for name in ("self_account", "payer_account", "trade_time", *transaction_time.FIELDS)}
                    entries[str(key)] = dict(entry, id=str(key))
        if len(found) != len(wanted) or len(entries) != len(needed):
            raise ValueError("incomplete analysis selection")
        if members:
            analytics._load_ledger_clocks(self.case_id, [found[int(key)] for key in members], members, entries=entries,
                                          payment_clocks=self.payment_clocks)
        return found

    def _exceptional(self, selected):
        """Find *all* confirmed members of an event without a supplied group.

        An unconfirmed reference supplies no event order. A flow without
        an event reads only its own posting, unless it belongs to a confirmed
        event. This is the same partition as analytics._read_posting_orders.
        """
        known = {key: own for _, key, own, _ in selected}
        events = sorted({event for _, _, _, event in selected if event})
        rows = db.q_raw("""select flow_id,event_id from event_members
                where case_id=? and status='confirmed'
                  and (flow_id in (select unnest(?::bigint[])) or event_id in (select unnest(?::varchar[])))""",
                [self.case_id, sorted(known), events])
        named = {row["flow_id"]: row["event_id"] for row in rows if row["event_id"]}
        missing = sorted(named.keys() - known.keys())
        if missing:
            source = (scoped_flows.among(self.case_id, missing) if len(missing) <= 16_384
                      else db.case_flows(self.case_id))
            known.update((row["id"], row["self_account"]) for row in db.q_raw(
                f"select id,self_account from {source} where case_id=? and id in (select unnest(?::bigint[]))",
                [self.case_id, missing]))
        unique = defaultdict(dict)
        for key, event in named.items():
            if own := known.get(key):
                unique[event][own] = None if own in unique[event] else key
        for pos, key, own, event in selected:
            if event:
                for account, entry in unique[event].items():
                    if entry is not None:
                        yield pos, account, entry
            elif own and key not in named:
                yield pos, own, key

    def _posting_orders(self):
        """One complete metadata request per page, including exceptional events."""
        from . import event_resolution
        for page in _page(self.page_size, self.core.tied()):
            owners = self.core.entry_owners(page)
            posted = dict(self.core.postings([key for key, _ in owners]))
            lookups, exceptional = [], []
            for pos, (key, own) in zip(page, owners, strict=True):
                if key in posted:
                    unique = {}
                    for entry, account in posted[key]:
                        if account:
                            unique[account] = None if account in unique else entry
                    if len(unique) == 1 and (order := self.payment_clocks.get(key)) is not None:
                        unique[next(iter(unique))] = order
                    lookups.extend((pos, account, entry) for account, entry in unique.items() if entry is not None)
                elif (fact := self.decisions.get(key)) and (
                        fact.get("fact_event_id") or fact["observation_count"] > 1):
                    exceptional.append((pos, key, own, fact.get("fact_event_id")))
                elif own:
                    lookups.append((pos, own, key))
            found = []
            if exceptional:
                lookups.extend(self._exceptional(exceptional))
            if lookups:
                orders = event_resolution.analysis_orders(self.case_id, (k for _, _, k in lookups))
                if orders is not None:
                    self.core.set_physical_orders(lookups, orders)
                    del orders
                    continue
                metadata = event_resolution.ledger_metadata(self.case_id, sorted({str(k) for _, _, k in lookups}))
                for pos, account, entry in lookups:
                    info = metadata.get(str(entry))
                    if info and info.get("posting_order") and info.get("order_scopes"):
                        found.append((pos, account, entry, str(info["posting_order"]), list(info["order_scopes"])))
                del metadata
            self.core.set_orders(found)

    def _display(self, indices):
        from . import analytics
        if not indices:
            return {}
        positions = sorted(set(indices))
        descriptions = self.core.details(positions)
        raw = self._read([value[0] for value in descriptions])
        orders = defaultdict(dict)
        for pos, account, entry, number, scopes in self.core.orders_for(positions):
            orders[pos][account] = {"id": str(entry), "posting_order": number, "order_scopes": scopes}
        result = {}
        for pos, value in zip(positions, descriptions):
            key = value[0]
            row = raw[key]
            row["_day_only"] = value[-1]
            if pos in orders:
                row["_ledger_orders"] = orders[pos]
            analytics._clock(row)
            wall = row["trade_time"]
            if wall is None or row.get("trade_time_utc") is not None:
                row["trade_time_wall"] = wall
            if row.get("trade_time_utc") is not None:
                row["trade_time"] = transaction_time.public(row)["trade_time_utc"]
            else:
                row["trade_time"] = transaction_time.text(wall) or ""
            row["amount"] = money_decimal(row["amount"]) if row["amount"] is not None else None
            result[pos] = row
        return result

    def _path_relations(self):
        from . import analytics, counterparty
        self.leaves, self.observed = {}, set()
        special = defaultdict(set)
        for item in funds_projection.observation_edges(
                self.case_id, "select * from effective_flows where case_id=?", [self.case_id]):
            pair = item["payer_account"], item["payee_account"]
            special[item["fact_id"]].add(pair)
            self.observed.update(pair)
        extra = [(key, a, b) for key, pairs in special.items() for a, b in sorted(pairs)]
        self.core.add_relations([], extra)
        # Resolve only missing ends. A name leaf belongs to its own ledger;
        # an internal movement gets no fabricated counterparty.
        with db.raw_rows(f"""select id,payer_account,payee_account,payer_name,payee_name,own_transfer
                           from {db.case_flows(self.case_id)} where case_id=?
                           and (coalesce(payer_account,'')='' or coalesce(payee_account,'')='')""",
                         [self.case_id]) as stream:
            part = []
            for row in stream:
                if row["id"] in self.hidden or not (ends := analytics._name_leaf(row)):
                    continue
                key = ends[0] if not row["payer_account"] else ends[1]
                label = counterparty.leaf_name(row["payer_name"] if not row["payer_account"] else row["payee_name"])
                self.leaves[key] = label
                part.append((row["id"], key, label))
                if len(part) == 4096:
                    self.core.add_relations(part, [])
                    part.clear()
            if part:
                self.core.add_relations(part, [])

    def resolve(self, token, *, observed=False, terminals=False):
        request = token, observed, terminals
        if request in self._subjects:
            return self._subjects[request]
        [(_, exact, names)] = self.core.matches([token])
        if exact or observed and token in self.observed or terminals and token in self.leaves:
            return {token}
        aliases = set()
        for end in ("payer", "payee"):
            aliases.update(item["account"] for item in db.q_raw(f"""
                select distinct f.{end}_account account from {db.case_flows(self.case_id)} f
                left join resolution_entities e on e.entity_id=f.{end}_account and e.case_id=f.case_id
                where f.case_id=? and coalesce(f.{end}_account,'')<>''
                  and f.id not in (select unnest(?::bigint[]))
                  and (? in (f.raw_{end}_account, f.{end}_display_account, e.account_number)
                       or list_contains(json_extract_string(e.details_json,'$.cards[*]'),?))""",
                [self.case_id, list(self.hidden), token, token]) if item["account"])
        leaves = {k for k, v in self.leaves.items() if v == token} if terminals else set()
        self._subjects[request] = aliases or (set(names) | leaves)
        return self._subjects[request]

    def run(self, algorithm, key, options):
        from . import analytics
        apart = analytics._SET_APART.get(key)
        groups = defaultdict(list)
        for unit, utc, counts in self.parts:
            basis = "all" if key in ("outliers", "paths") else ("utc" if utc else "unqualified")
            groups[unit, basis].append((unit, counts))
        by_currency, combined, possible = [], [], []
        with localcontext() as context:
            context.prec = 50
            for (unit, basis), totals in sorted(groups.items()):
                unknown, dates = 0, 0
                if key == "cycles":
                    group, rows = self._cycles(unit, basis == "utc", options)
                elif key == "pairs":
                    group, rows, unknown, dates = self._fast(unit, basis == "utc", options)
                elif key == "paths":
                    group, rows = self._paths(unit, options)
                else:
                    group = self._outliers(unit, options)
                if key != "outliers":
                    analytics._project_results(list(rows.values()), key, group)
                group["statistics_policy"] = funds_projection.SELECTION_POLICY
                group["funds"], group["transactions"] = _values(totals)
                group["unassessed_observations"] = unknown + sum(
                    values[-2 if key in ("outliers", "paths") else -1] for _, values in totals)
                group["date_only_observations"] = dates
                group["currency"], group["time_basis"] = unit, basis
                for item in group[key] + group.get(apart, []):
                    item["currency"] = unit
                by_currency.append(group)
                combined.extend(group[key])
                possible.extend(group.get(apart, []))
        return analytics._combined(self, algorithm, key, by_currency, combined, apart, possible, options)

    def _paths(self, unit, options):
        from . import analytics
        budget = analytics.PATH_SEARCH_BUDGET
        limits = options["max_hops"], options["max_paths"], options["neighbor_limit"], budget
        srcs, dsts = options["src_accounts"], options["dst_accounts"]
        routes, reached, steps, count, exhausted, pruned, limited = self.core.paths(
            unit, srcs, dsts, options["order"] == "time", limits)
        records = self._display([p for positions, _, _ in routes for p in positions])
        paths = []
        for positions, nodes, names in routes:
            rows = [records[p] for p in positions]
            legs = [{"id": row["id"], "from": nodes[i], "to": nodes[i + 1], "from_name": names[i],
                     "to_name": names[i + 1], "amount": row["amount"], "time": row["trade_time"],
                     "no": row["trade_no"] or "", "currency": row["currency"]} for i, row in enumerate(rows)]
            paths.append(dict(path=legs, hops=len(legs), start_time=legs[0]["time"], end_time=legs[-1]["time"],
                              **analytics._sequence_timing(rows, nodes[1:-1])))
        search = dict(budget=budget, steps=steps, budget_exhausted=exhausted, neighbor_pruned=pruned,
                      start_pruned=False, complete=not (exhausted or pruned), matches_considered=count,
                      result_limited=limited)
        result = {k: v for k, v in options.items() if k not in ("neighbor_limit", "max_paths")}
        result.update(paths=paths, search=search, count=len(paths), truncated=not search["complete"] or limited)
        if not srcs:
            result["note"] = "起点账号或户名在当前案件中没有匹配到账户"
        elif not dsts:
            result["note"] = "终点账号或户名在当前案件中没有匹配到账户"
        elif not reached:
            result["note"] = "起点无法到达终点"
        return result, records

    def _cycles(self, unit, utc, options):
        from . import analytics
        maximum, length, days = options["max_cycles"], options["max_len"], options["window_days"]
        chosen = options.get("subject_accounts")
        limits = (length, maximum, _cents(options["min_total"]), days, options["budget"], options["start_top"])
        certain, maybe, steps, considered, exhausted, pruned, limited = self.core.cycles(
            unit, utc, limits, sorted(chosen) if chosen is not None else None)
        records = self._display([pos for path, *_ in certain + maybe for pos in path])

        def render(item, within):
            path, names, low, high = item
            rows = [records[pos] for pos in path]
            edges = [{"id": row["id"], "from": row["payer_account"], "to": row["payee_account"],
                      "amount": row["amount"], "time": row["trade_time"], "currency": row["currency"]}
                     for row in rows]
            first, last = edges[0]["amount"], edges[-1]["amount"]
            shortest, longest = (round(timedelta(microseconds=span) / _DAY, 1) for span in (low, high))
            return dict(accounts=[edge["from"] for edge in edges], edges=edges, len=len(edges),
                        start_time=edges[0]["time"], end_time=edges[-1]["time"],
                        span_days=longest if low == high else None, span_days_min=shortest, span_days_max=longest,
                        window_fit="within" if within else "possible", first_outflow=first, last_inflow=last,
                        return_ratio=round(float(last / first), 4) if first else None,
                        accounts_names=names, loop_names=names + names[:1], **analytics._sequence_timing(rows))

        search = dict(budget=options["budget"], steps=steps, budget_exhausted=exhausted, neighbor_pruned=False,
                      start_pruned=pruned, complete=not (exhausted or pruned), matches_considered=considered,
                      result_limited=limited)
        return dict(count=len(certain), max_len=length, window_days=days, cycles=[render(x, True) for x in certain],
                    possible_count=len(maybe), possible_cycles=[render(x, False) for x in maybe], search=search,
                    truncated=not search["complete"] or limited), records

    def _fast(self, unit, utc, options):
        from . import analytics
        tolerance = options["tolerance"]
        # Normal tolerances compare integer products, including the boundary.
        # For a long Decimal compute the original 50-digit boundary per distinct
        # amount, without ever expanding an arbitrary exponent into a denominator.
        exact = {}
        if tolerance == 0:
            numerator, denominator = 0, 1
        elif tolerance.as_tuple().exponent >= -19:
            numerator, denominator = tolerance.as_integer_ratio()
        else:
            numerator, denominator = 0, 1
            for value in self.core.values(unit, utc):
                amt = _amount(value)
                floor = (amt * (1 - tolerance)).scaleb(2).to_integral_value(rounding=ROUND_CEILING)
                diff = (amt * tolerance).scaleb(2).to_integral_value(rounding=ROUND_FLOOR)
                exact[value] = int(floor), int(diff)
        subjects = options["subjects"]
        limits = (options["window_minutes"], _cents(options["min_amount"]), options["max_pairs"],
                  numerator, denominator)
        pairs, unknown, dated = self.core.fast(unit, utc, limits, exact,
                                              sorted(subjects) if subjects is not None else None)
        rows = self._display([pos for _, credit, debits in pairs for pos in [credit, *debits]])

        def render(account, credit, debits):
            def leg(row, key, side):
                return {"id": row["id"], "time": analytics._ledger_time_text(row, account),
                        "time_source": analytics._clock_source(row, account), "amount": row["amount"],
                        key: row[side + "_name"], key + "_acct": row[side + "_account"], "currency": row["currency"]}
            incoming = rows[credit]
            outgoing = [rows[pos] for pos in debits]
            total = sum(row["amount"] for row in outgoing)
            delay = analytics._ledger_clock(outgoing[-1], account)[0] - analytics._ledger_clock(incoming, account)[0]
            return dict(account=account, in_flow=leg(incoming, "from", "payer"),
                        out_flows=[leg(row, "to", "payee") for row in outgoing], out_total=total,
                        diff=total - incoming["amount"], max_delay_min=round(delay.total_seconds() / 60, 1))

        return (dict(count=len(pairs), window_minutes=options["window_minutes"], tolerance=float(tolerance),
                     min_amount=options["min_amount"], pairs=[render(*pair) for pair in pairs]), rows, unknown, dated)

    def _outliers(self, unit, options):
        from . import analytics
        subjects, sigma = options["subjects"], options["sigma"]
        features = self.core.features(unit, sorted(subjects) if subjects is not None else None)
        if len(features) < 5:
            return dict(count=0, sigma=sigma, outliers=[])
        dims = ["cnt", "total", "night", "round", "counter_size", "avg_amount"]
        data = [dict(account=k, name=name, cnt=n, total=_amount(value), night=night, round=rounded,
                     counter_size=peers, avg_amount=(_amount(value) / n).quantize(CENT, rounding=ROUND_HALF_EVEN))
                for k, name, n, value, night, rounded, peers in features]
        del features
        group = analytics._rank_outliers(data, dims, sigma, options["top"])
        del data
        items = {item["account"]: item for item in group["outliers"]}
        if not items:
            return group
        # Only members of a pending group can affect its count. Every record of
        # a folded fact is retained. No per-account expansion of a million
        # unrelated singletons into an unnest parameter.
        if self._pending is None:
            self._pending = [r["flow_id"] for r in db.q_raw("""
                select flow_id from mirror_group_members where case_id=?
                union select flow_id from same_side_group_members where case_id=?""", [self.case_id] * 2)]
        selections, ordered = [], []
        for key, sums, members in self.core.subset_totals(unit, list(items), self._pending):
            item = items[key]
            funds, fields = _values([(unit, sums)])
            item.update(funds=funds, transactions=fields,
                        metric_basis="confirmed_events" if funds["status"] == "exact" else "observation_clue")
            total = fields["amount_totals"][0]["amount"]
            if item["dim"] == "total":
                item["value"] = money_decimal(total) if total is not None else None
            elif item["dim"] == "cnt":
                item["value"] = fields["cnt"]
            elif item["dim"] == "avg_amount" and total is None:
                item["value"] = None
            ordered.append(item)
            postings = dict(self.core.postings(members))
            selections.append([[k, *(row for row, _ in postings.get(k, ()))] for k in members])
        for item, count in zip(ordered, funds_projection.undecided_among(self.case_id, selections)):
            item["undecided_groups"] = count
        return group
