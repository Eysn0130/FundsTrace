"""Questions left by two incomplete statements, never proof of a payment.

Compare only active bank registers, preserving each physical occurrence. Amounts and
direction are exact. Do not assign an identity, fill a missing counterparty,
invent midnight or choose a winner among contemporaneous postings.
"""
from bisect import bisect_right
from collections import defaultdict
from itertools import chain, groupby

from . import account_identity, booking_clocks as clocks, counterparty, db, listed_books, native
from .services import import_posting_overlap as overlap


_SHORT = 3
_SCAN_ROWS = 32_768


def scopes(case):
    """Find owners which must still go through either full comparison.

    Only use one fixed reading of the same keys as _placed. Include even
    ineligible documents and both directions. An exception in this larger
    set just keeps an extra owner. Registrations select a plan only.
    """
    unrestricted = None, None
    if native.core is None or not (db.in_read_snapshot() or db._lock._is_owned()):
        return unrestricted
    if any(c.isdigit() for word in overlap._PLACEHOLDERS for c in word):
        return unrestricted
    sizes = db.q_raw("""select s.parser_version,sum(m.row_count) n
            from import_members m join import_sources s using(case_id,source_id)
            semi join import_source_operations op on op.case_id=m.case_id and op.source_id=m.source_id and op.active
            where m.case_id=? group by s.parser_version""", [case])
    if sum(r["n"] for r in sizes if overlap.same_side_kind(r["parser_version"])) < _SCAN_ROWS:
        return unrestricted
    book = db.ledger_keys(case)
    sql = f"""select f.self_account,coalesce(f.currency,''),trim(coalesce(f.trade_no,'')),
                     cast(cast(f.balance as decimal(22,2))*100 as hugeint)
                from {book} f
               where f.case_id=? and coalesce(f.self_account,'')<>'' and f.amount>0 and f.trade_time is not null
               order by 1,2"""
    try:
        scan = native.core.StatementScan(clocks.ISSUER_DIGITS, _SHORT)
        with db.raw_rows(sql, [case], batches=True) as pages:
            for page in pages:
                scan.extend(page)
        return scan.finish()
    except native.core.Declined:
        return unrestricted


def _possible(case, documents, owners=None):
    """Read complete day buckets across owners or documents. Another copy
    of an existing observation alone cannot open a question.
    """
    # Preserve the cross-owner and document multiplicity windows, including
    # out-of-scope accounts. Apply the filter only to their output.
    params = [*documents, case, case]
    selected = ""
    if owners is not None:
        params.append(owners)
        selected = "where own in (select unnest(?::varchar[]))"
    sql = clocks._placed(case) + f""", candidates as (
        select id,own,owner_name,paid,currency,amount,utc,moment,serial,peer,named,balance,doc,cast(moment as date) day_
        from placed where currency<>''
        window day_book as (partition by paid,currency,amount,utc,cast(moment as date))
        qualify min(own) over day_book<>max(own) over day_book
                or (min(doc) over day_book<>max(doc) over day_book and min(id) over day_book<>max(id) over day_book))
        select id,own,owner_name,paid,currency,amount,utc,moment,serial,peer,named,balance,day_,list(doc) documents
        from candidates {selected} group by all order by paid,currency,amount,utc,day_,id"""
    with db.raw_rows(sql, params) as rows:
        for _, found in groupby(rows, lambda r: (r["paid"], r["currency"], r["amount"], r["utc"], r["day_"])):
            yield found


def _support(row):
    """Use a short sequence as a possible counter only on the same
    account. A missing reference cannot supply an issuer or a party.
    """
    value = overlap.stated_trade_no({"trade_no": row["serial"]})
    if not value:
        return "blank"
    if clocks._serial_family(value, row["moment"]):
        return "number"
    if len(value) <= _SHORT and value.isascii() and value.isdigit():
        return "short"


def _compatible(a, b):
    return ((a["own"] != b["own"] or a["documents"].isdisjoint(b["documents"]))
            and (a["balance"] is None or b["balance"] is None or a["balance"] == b["balance"])
            and not account_identity.names_apart((a["owner_name"],), (b["owner_name"],))
            and clocks._party(a, b) != "apart")


def _collect(case, documents, owners=None):
    """Reduce identical observations to blocks before comparing them.
    Keep different statements, parties, balances and occurrences separate.
    """
    issued = {}
    partial = []
    series = defaultdict(lambda: defaultdict(list))
    for found in _possible(case, documents, owners):
        exact = defaultdict(lambda: defaultdict(dict))
        day = defaultdict(lambda: defaultdict(list))
        numbers = defaultdict(list)
        for row in found:
            if row["own"].startswith(clocks._WALLET) or not (kind := _support(row)):
                continue
            row["documents"] = frozenset(row["documents"])
            if row["peer"] and not counterparty.given(row["peer"]):
                continue
            peer = row["peer"]
            if kind == "number":
                reading = overlap._number_reading(row["serial"])
                numbers[reading].append(row)
            if kind == "blank" and peer:
                key = (row["paid"], row["currency"], row["amount"], row["utc"], row["moment"], peer)
                day[key][row["own"]].append(row)
            # A full reference beside a counter, or a number with no
            # counterparty beside a counterparty with no reference.
            role = kind if peer else "missing" if kind == "number" else None
            if role:
                shape = peer, row["owner_name"], row["named"], row["balance"], row["documents"]
                blocks = exact[row["own"], row["moment"]][role]
                blocks.setdefault(shape, []).append(row)
        series.update((k, v) for k, v in day.items() if len(v) > 1)
        for reading, candidates in numbers.items():
            if len(candidates) != 2:
                continue
            a, b = candidates
            if (a["own"] == b["own"] or not a["peer"] or a["peer"] != b["peer"]
                    or not _compatible(a, b)):
                continue
            key = overlap._merged(reading)
            if key in issued:
                issued[key] = None
            else:
                issued[key] = a, b
        for groups in exact.values():
            for origin, weaker in (("number", "short"), ("missing", "blank")):
                if origin in groups and weaker in groups:
                    partial.append((tuple(groups[origin].values()), tuple(groups[weaker].values())))
    return {k: pair for k, pair in issued.items() if pair}, partial, series


def _consistent(left, right):
    """Additional issued columns keep their own headings and roles.
    No shared number, blank or short counter overrides a contradiction.
    """
    scope, numbers = left
    other, claims = right
    if scope and other and scope != other:
        return False
    return all(overlap.vector_relation(dict(a), dict(b)) != "distinct" for a in numbers for b in claims)


def _supported(series, evidence):
    """Require the distinct parties themselves to have eligible originals."""
    for key, owners in list(series.items()):
        for owner, visits in list(owners.items()):
            kept = [row for row in visits if row["id"] in evidence]
            if kept:
                owners[owner] = kept
            else:
                del owners[owner]
        if len(owners) < 2:
            del series[key]


def _shared_balances(series):
    """Keep an unnumbered occurrence only if another account can
    have the same balance on this movement. An absent balance can
    correspond to *any* amount. Never project it as a zero.
    """
    for key, owners in series.items():
        if len(owners) < 2:
            continue
        first, shared = {}, set()
        for owner, visits in owners.items():
            for row in visits:
                value = row["balance"]
                if first.setdefault(value, owner) != owner:
                    shared.add(value)
        other = {}
        for owner, visits in owners.items():
            if None in shared or (None in first and first[None] != owner):
                other[owner] = visits
            else:
                kept = [row for row in visits if row["balance"] is None or row["balance"] in shared]
                if kept:
                    other[owner] = kept
        if len(other) > 1:
            yield key, other


def _profiles(series, individual, evidence):
    """Books with the same movements and compatibility fields can be
    compared once. Do not identify accounts or collapse visits. A row
    with a standing ledger claim still needs its own comparison.
    """
    by_owner = defaultdict(set)
    for key, owners in series.items():
        if len(owners) > 1:
            for owner in owners:
                by_owner[owner].add(key)
    same = defaultdict(list)
    for owner, keys in by_owner.items():
        if len({key[-1] for key in keys}) < account_identity.BAR.counters:
            continue
        facts = set()
        for key in keys:
            for row in series[key][owner]:
                if row["id"] in individual:
                    break
                facts.add((key, _shape(row, evidence)))
            else:
                continue
            break
        else:
            # Exactly one shape per movement. All occurrences stay.
            if len(facts) == len(keys):
                same[frozenset(facts)].append(owner)
                continue
        same[owner].append(owner)
    return list(same.values()), by_owner


def _shape(row, evidence):
    return row["owner_name"], row["named"], row["balance"], evidence.get(row["id"])


def _common(series, individual, evidence):
    """Separate a set of exact common movements from differing tails.
    Require independent support from the very same owners. A common
    subset lends no support to any owner outside that subset.
    """
    by_members = defaultdict(list)
    for key, owners in series.items():
        rows = (row for visits in owners.values() for row in visits)
        example = _shape(next(iter(owners.values()))[0], evidence)
        if all(r["id"] not in individual and _shape(r, evidence) == example for r in rows):
            by_members[frozenset(owners)].append(key)
    return {key for keys in by_members.values()
            if len({k[-1] for k in keys}) >= account_identity.BAR.counters for key in keys}


def _varied(series, *, individual=frozenset(), evidence=None, focus=None):
    """Require varied counterparties on the same exact movements.
    A block paired with itself means every pair from *different*
    owners in that block. Do not multiply two runs of occurrences.
    """
    evidence = evidence or {}
    series = dict(_shared_balances(series))
    common = _common(series, individual, evidence)
    for key in common:
        if focus is None or (len(series[key]) == 2 and focus in series[key]):
            block = [row for visits in series[key].values() for row in visits]
            yield block, block
    if len(common) == len(series):
        return
    profiles, keys = _profiles(series, individual, evidence)
    index = {owner: i for i, owners in enumerate(profiles) for owner in owners}
    by_balance = defaultdict(lambda: defaultdict(set))
    for key, owners in series.items():
        if key in common:
            continue
        for owner, visits in owners.items():
            if owner in index:
                for row in visits:
                    by_balance[key][row["balance"]].add(index[owner])

    def blocks(owners, key):
        found = defaultdict(list)
        for owner in owners:
            for row in series[key][owner]:
                found[_shape(row, evidence)].append(row)
        return found.values()

    def matches(left, right, key):
        first, second = blocks(left, key), blocks(right, key)
        for x in first:
            for y in second:
                a, b = x[0], y[0]
                if _compatible(a, b) and (not evidence or _consistent(evidence[a["id"]], evidence[b["id"]])):
                    yield x, y

    for i, left in enumerate(profiles):
        if focus is not None and index.get(focus) != i:
            continue
        possible = keys[left[0]] - common
        if len(left) > 1:
            for key in possible:
                block = [row for owner in left for row in series[key][owner]]
                yield block, block
        others = set()
        for key in possible:
            balances = by_balance[key]
            for row in series[key][left[0]]:
                if row["balance"] is None:
                    for indices in balances.values():
                        others.update(indices)
                    break
                others.update(balances[row["balance"]])
                others.update(balances.get(None, ()))
        for j in sorted(others):
            if i == j or (focus is None and i > j):
                continue
            right = profiles[j]
            shared = keys[left[0]] & keys[right[0]]
            if common.isdisjoint(shared):
                peers = set()
                if len({key[-1] for key in shared}) < account_identity.BAR.counters:
                    continue
                for key in shared:
                    if key[-1] not in peers and next(matches(left, right, key), None):
                        peers.add(key[-1])
                    if len(peers) >= account_identity.BAR.counters:
                        break
                else:
                    continue
            for key in shared - common:
                yield from matches(left, right, key)


def _owners(series):
    """Only participating owners can need the original cells below."""
    peers = defaultdict(set)
    for key, owners in series.items():
        for owner in owners:
            peers[owner].add(key[-1])
    return {o for o, parties in peers.items() if len(parties) >= account_identity.BAR.counters}


def axes(bands):
    """Disjoint cross-owner comparisons for paging and open decisions.

    A pair appears at the unique split separating its owners. A visit is
    never compared with another visit by its own owner here. A level
    requires at most one label per row, even for a large shared payroll.
    """
    groups = defaultdict(lambda: defaultdict(list))
    for flow, (band, owner) in bands.items():
        groups[band][owner].append(flow)
    pending = [list(owners.values()) for owners in groups.values()]
    while pending:
        signature, relation, following = {}, {}, []
        for visits in pending:
            if all(len(block) == 1 for block in visits):
                label = visits[0][0]
                signature.update((block[0], label) for block in visits)
                relation[label, label] = "statement"
                continue
            mid = len(visits) // 2
            left, right = visits[:mid], visits[mid:]
            for half in (left, right):
                signature.update((flow, half[0][0]) for block in half for flow in block)
                if len(half) > 1:
                    following.append(half)
            a, b = left[0][0], right[0][0]
            relation[a, b] = relation[b, a] = "statement"
        yield signature, relation
        pending = following


def _issued(case, documents, candidates):
    """An issued-looking prefix may just be a local row counter. Check
    the surrounding entries in its entire original book before using it.
    """
    wanted = defaultdict(set)
    for row in candidates:
        if _support(row) == "number":
            for doc in row["documents"]:
                wanted[row["own"], doc].add(overlap._number_reading(row["serial"]))
    valid = {}
    if wanted:
        sql = clocks._placed(case, True) + """
            select own,doc,serial,moment from placed where serial<>'' order by own,doc,moment,id"""
        owners = sorted({key for key, doc in wanted})
        with db.raw_rows(sql, [*documents, case, case, owners]) as rows:
            for key, group in groupby(rows, lambda r: (r["own"], r["doc"])):
                if key in wanted:
                    valid[key] = clocks._issuer((r["serial"], r["moment"]) for r in group) & wanted[key]
    return valid


def _prepare(case, documents, rows, existing, include=None):
    """Supplementary evidence never borrows a different registration's
    number. Exclude conflicting scope, related references and wallet rows.
    """
    from . import same_side_pairs as side

    numbers, possible, series = _collect(case, documents, include)
    claims = {key: (a["id"], b["id"]) for key, (a, b) in numbers.items()}
    valid = listed_books.unchallenged(case, claims)
    if valid:
        by_id = {row["id"]: row for pair in numbers.values() for row in pair}
        possible.extend((([by_id[a]],), ([by_id[b]],)) for a, b in valid)
    candidates = {r["id"]: r for pair in possible for side_ in pair for block in side_ for r in block}
    owners = _owners(series)
    candidates.update((r["id"], r) for group in series.values()
                      for own, block in group.items() if own in owners for r in block)
    if not candidates:
        return None, 0
    missing = sorted(candidates.keys() - rows.keys())
    for start in range(0, len(missing), 4096):
        rows.update(side._rows(case, missing[start:start+4096]))
    confirmed = side._confirmed(case, candidates)
    legs = {r["flow_id"]: r["leg"] for r in db.q_raw("""
        select flow_id,leg from standing_ledger_leg_folds
          where case_id=? and held is null and flow_id in (select unnest(?::bigint[]))""", [case, sorted(candidates)])}
    issued = _issued(case, documents, candidates.values())
    eligible = set()
    for flow, row in candidates.items():
        if flow in confirmed:
            continue
        if _support(row) == "number" and any(overlap._number_reading(row["serial"])
                not in issued.get((row["own"], doc), ()) for doc in row["documents"]):
            continue
        entries = rows.get(flow)
        if not entries or any(entry["issued"] is None or
                (entry["trade"] in entry["issued"].values()
                 and entry["trade"] not in overlap.own_readings(entry["issued"]).values())
                for entry in entries):
            continue
        eligible.add(flow)

    evidence = {}
    for scope, _, block in clocks._batches(sorted(eligible), rows, legs):
        for flow in block:
            readings = frozenset(tuple(sorted(r["issued"].items())) for r in rows[flow] if r["issued"])
            support = scope, readings
            if len(readings) < 2 or _consistent(support, support):
                evidence[flow] = support

    def batches(block, cross):
        # Shas separate prints of one account. For two accounts, keep
        # visits from every compatible original in the same block.
        parts = defaultdict(list)
        for row in block:
            flow = row["id"]
            if flow in evidence:
                sources = None if cross else frozenset(r["member_sha256"] for r in rows[flow])
                parts[evidence[flow], sources, flow if flow in legs else None].append(flow)
        return [(support, shas, tuple(ids)) for (support, shas, _), ids in parts.items()]

    _supported(series, evidence)
    individual = existing | legs.keys()

    def matched(focus):
        for first, second in possible:
            if focus is not None:
                hits = tuple(block for block in first if any(r["id"] == focus for r in block))
                if hits:
                    first = hits
                else:
                    second = tuple(block for block in second if any(r["id"] == focus for r in block))
                    if not second:
                        continue
            for left in first:
                for right in second:
                    if _compatible(left[0], right[0]):
                        yield left, right

    def compare(focus=None):
        owner = candidates[focus]["own"] if focus is not None else None
        varied = _varied(series, individual=individual, evidence=evidence, focus=owner)
        for left, right in chain(matched(focus), varied):
            if left is right:
                # A single signature and scope for each movement across
                # accounts, with no existing ledger members or other prints.
                parts = defaultdict(list)
                for row in left:
                    parts[row["own"]].append(row["id"])
                blocks = tuple(tuple(sorted(ids)) for ids in parts.values())
                if len(blocks) == 2:
                    yield blocks[0], blocks[1], True
                elif len(blocks) > 2:
                    yield blocks, None, True
                continue
            cross = left[0]["own"] != right[0]["own"]
            targets = batches(right, cross)
            for x, first, a in batches(left, cross):
                for y, second, b in targets:
                    if not _consistent(x, y) or (not cross and not first.isdisjoint(second)):
                        continue
                    if a[0] in legs and legs[a[0]] == legs.get(b[0]):
                        continue
                    yield a, b, cross

    return compare, len(candidates)


def _refine(blocks, limit):
    """An observation can support two questions for different reasons.
    Partition by participation before indexing. Keep each physical pair
    once and never expand the product of two repeated runs.
    """
    membership = defaultdict(list)
    for i, pair in enumerate(blocks):
        for side, members in enumerate(pair):
            for flow in members:
                membership[flow].append((i, side))
    groups = defaultdict(list)
    for flow, labels in membership.items():
        groups[tuple(labels)].append(flow)
    parts = defaultdict(list)
    for labels, members in groups.items():
        block = tuple(sorted(members))
        for label in labels:
            parts[label].append(block)
    found = {}
    for i in range(len(blocks)):
        for a in parts[i, 0]:
            for b in parts[i, 1]:
                found[min(a[0], b[0]), max(a[0], b[0])] = a, b
                if len(found) > limit:
                    return None
    return list(found.values())


class _Wide:
    """Replay large, irregular comparisons from this frozen set of facts.

    Only the components, number of later neighbours per flow and one
    neighbour list are needed for an ordered page. Never retain an edge
    for every pair of eligible rows. No later query or file read is made.
    """
    def __init__(self, blocks, complete, existing):
        self._blocks = blocks
        self._existing = existing
        self._labels = {flow: side[0] for pair in complete for side in pair for flow in side}
        self._known = {frozenset((a[0], b[0])) for a, b in complete}
        self._last = None
        self._near = set()
        self.later = {}
        self.singles = {}

    def _parts(self, block):
        parts = defaultdict(list)
        for flow in block:
            parts[self._labels.get(flow)].append(flow)
        return parts

    def _unique(self, left, right):
        # Supplemental blocks are disjoint by role or movement. A
        # complete statement may already have asked the very same pair.
        if self._existing.isdisjoint(left) or self._existing.isdisjoint(right):
            yield left, right
            return
        a, b = self._parts(left), self._parts(right)
        for x, first in a.items():
            for y, second in b.items():
                if frozenset((x, y)) not in self._known:
                    yield first, second

    def connect(self, joined, bands):
        for left, right, cross in self._blocks():
            if right is None:
                bands.append(left)
                continue
            if cross and len(left) == len(right) == 1 and left[0] not in self._existing and right[0] not in self._existing:
                # Only considered if the final component has two members.
                a, b = sorted((left[0], right[0]))
                self.singles.setdefault(a, b)
            for first, second in self._unique(left, right):
                first, second = sorted(first), sorted(second)
                for group, other in ((first, second), (second, first)):
                    for flow in group:
                        joined.union(first[0], flow)
                        count = len(other) - bisect_right(other, flow)
                        self.later[flow] = self.later.get(flow, 0) + count

    def neighbours(self, flow):
        if flow not in self.later:
            return ()
        if flow != self._last:
            near = set()
            for left, right, _ in self._blocks(flow):
                if right is None:
                    continue
                for first, second in self._unique(left, right):
                    if flow in first:
                        near.update(second)
                    elif flow in second:
                        near.update(first)
            self._last, self._near = flow, near
        return self._near

    def includes(self, left, right):
        return right in self.later and right in self.neighbours(left)


def _index(complete, existing, blocks, limit):
    additions, isolated, bands = [], set(), []
    cost = 0
    for a, b, cross in blocks():
        if b is None:
            bands.append(a)
            continue
        cost += len(a) + len(b)
        if cost > limit:
            break
        additions.append((a, b))
        if cross and len(a) == len(b) == 1 and a[0] not in existing and b[0] not in existing:
            isolated.add(tuple(sorted((a[0], b[0]))))
    else:
        compact = _refine(complete + additions, limit) if additions else complete
        if compact is not None:
            return compact, isolated, bands, None
    return complete, set(), [], _Wide(blocks, complete, existing)


def questions(case, rows, owners=None):
    complete = listed_books.questions(case)
    if owners == []:
        return complete, set(), [], None
    documents = clocks._documents(case, single=True)
    if not documents:
        return complete, set(), [], None
    existing = {flow for pair in complete for side in pair for flow in side}
    blocks, count = _prepare(case, documents, rows, existing, owners)
    if not blocks:
        return complete, set(), [], None
    # Bound both the input incidence list and any splits caused by
    # overlapping reasons. The budget changes representation only.
    return _index(complete, existing, blocks, max(4096, 4*count))
