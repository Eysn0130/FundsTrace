"""Standing mirror answers on observations and on same-side payments.

Retain one occurrence per decision member. A negative names a rectangle,
never an enumerated list of pairs. The business rules (source rebinding,
clocks, model scope, row shape and eligibility) are supplied by the caller.
"""
from bisect import bisect_right
from collections import Counter, defaultdict


def _pair(a, b):
    return frozenset((a, b))


class Answers:
    def __init__(self, events, positions, decisions, index):
        self.rows = positions
        self.decisions = decisions
        self.keys, self.events = [], []
        for key, event in events:
            self.keys.append(key)
            self.events.append(event)
        self.history = index(self.events)
        self.same = {}
        for at in self.history.surviving():
            _, (a,), (b,) = self.events[at]
            if a in self.rows and b in self.rows:
                self.same[_pair(a, b)] = at

    def get(self, pair, default=None):
        if len(pair) != 2 or not pair <= self.rows.keys():
            return default
        if (at := self.same.get(pair)) is not None:
            return "same", self.keys[at]
        if (at := self.history.excluded_at(*pair)) is not None:
            return "separate", self.keys[at]
        return default

    def named(self, selected):
        """Pairs for the requested anchors only, in original row order."""
        wanted = sorted(self.rows.keys() & selected)
        if not wanted:
            return
        every = sorted(self.rows)
        for a in every:
            other = every if a in selected else wanted
            for index in range(bisect_right(other, a), len(other)):
                pair = _pair(a, other[index])
                if fact := self.get(pair):
                    yield pair, fact

    def active_keys(self):
        keys = {self.keys[at] for at in self.same.values()}
        keys.update(self.keys[i] for i in self.history.witnessed(list(self.rows)))
        return sorted(keys)

    def _inserted(self, pair):
        """Resolve equal sequences as in the original ordered fact map.

        Re-answering a pair keeps its place. Displacing it by an affirmative
        sharing an endpoint removes the old entry. A later mention then has
        a new place. This is needed even with unique decision sequences if
        a historical whole answer supplies several pairs at once.
        """
        first, live = None, False
        a, b = pair
        for at, (apart, left, right) in enumerate(self.events):
            if a in left and b in right:
                first = first or (at, a, b)
                live = not apart
            elif b in left and a in right:
                first = first or (at, b, a)
                live = not apart
            elif not apart and live and (left[0] in pair or right[0] in pair):
                first, live = None, False
        return first


class Payments:
    """Replay only surviving original facts on their current representatives."""

    def __init__(self, answers, classes, rows):
        self.answers = answers
        self.classes = classes
        self.origins = defaultdict(list)
        for row in answers.rows:
            root = classes.rep(row)
            if root in rows:
                self.origins[root].append(row)
        self.eligible = {i for i in self.origins if rows[i]["shaped"] and not rows[i]["confirmed"]}
        self._orders = {}
        self._seq = [answers.decisions[key]["seq"] for key in answers.keys]
        # Two distinct answers with equal sequence are possible in older
        # stores. One whole-group answer can also name several pairs.
        self._shared = {s for s, n in Counter(self._seq).items() if n > 1}
        self._ties = len({d["seq"] for d in answers.decisions.values()}) != len(answers.decisions)
        self.cover = {}
        latest = {}
        for pair, at in sorted(answers.same.items(), key=lambda entry: self._order(*entry)):
            target = frozenset(map(classes.rep, pair))
            if len(target) == 2 and target <= self.origins.keys():
                self.cover[target] = pair, at
                for i in target:
                    latest[i] = at
        # A displaced answer never revives. Even a displaced affirmative
        # can still have retired an earlier exclusion on that payment.
        self.same = {pair: ("same", answers.keys[at]) for pair, (_, at) in self.cover.items()
                     if all(latest[i] == at for i in pair) and self._negative(pair) is None}

    def _order(self, pair, at):
        seq = self._seq[at]
        if seq not in self._shared:
            return seq, ()
        if pair not in self.answers.same:
            # Negative pairs can outnumber their source members quadratically.
            return seq, self.answers._inserted(pair)
        if pair not in self._orders:
            self._orders[pair] = self.answers._inserted(pair)
        return seq, self._orders[pair]

    def _negative(self, target):
        a, b = target
        if not self._ties:
            x, y = self.origins.get(a), self.origins.get(b)
            if not x or not y:
                return None
            index = self.answers.history
            at = (index.excluded_at(x[0], y[0]) if len(x) == len(y) == 1
                  else index.latest_between(x, y))
            if at is not None and (target not in self.cover or at > self.cover[target][1]):
                return at
            return None
        # In older stores with tied decision sequences the last answer
        # in replay order need not be last in map insertion order.
        found = None
        for x in self.origins.get(a, ()):
            for y in self.origins.get(b, ()):
                at = self.answers.history.excluded_at(x, y)
                if at is not None:
                    rank = self._order(_pair(x, y), at)
                    if found is None or rank > found[0]:
                        found = rank, at
        if found is not None and (target not in self.cover or found[0] > self._order(*self.cover[target])):
            return found[1]

    def get(self, target, default=None):
        if len(target) != 2:
            return default
        if target in self.same:
            return self.same[target]
        if (at := self._negative(target)) is not None:
            return "separate", self.answers.keys[at]
        return default

    def separate(self, a, b):
        x, y = self.classes.rep(a), self.classes.rep(b)
        return x != y and x in self.eligible and y in self.eligible and self._negative(_pair(x, y)) is not None

    def reopened(self, left, right):
        # A payment may hold several original rows. The compact rectangle
        # proof is usable only for one-to-one endpoints in this selection.
        ids = set(left).union(right)
        if not ids <= self.eligible or any(i in self.classes.members for i in ids):
            return None
        return self.answers.history.reopened(left, right)

    def members(self, selected):
        """Expanded records that have a live exclusion within this selection."""
        roots = self.eligible.intersection(map(self.classes.rep, selected))
        if len(roots) < 2:
            return ()
        if not self.classes.kept:
            return self.answers.history.members(list(roots))
        if self._ties:
            marked = {a for a in roots if any(self.separate(a, b) for b in roots)}
        else:
            rows = [(i, root) for root in roots for i in self.origins[root]]
            covered = [(*pair, at) for pair, (_, at) in self.cover.items() if pair <= roots]
            marked = set(self.answers.history.projected_members(rows, covered))
        return [i for i in selected if self.classes.rep(i) in marked]

    def all_members(self):
        result = self.members(self.eligible)
        return frozenset(i for root in result for i in self.classes.of(root))
