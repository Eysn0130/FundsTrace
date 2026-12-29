"""Optional typed input boundary for ft25-attempt/1. The pinned reader owns the join."""
from contextlib import contextmanager

from ..fresh import binary
from . import attempt_crosswalk as history, semantic as v1


def require_alias_types(rows):
    """A JSON array or object is a value, but cannot identify an attempt."""
    records = v1.parse(binary(rows))
    v1.fields(records, set(history.PARTIES))
    for party in history.PARTIES:
        v1.check(type(records[party]) is list, "malformed")
        for row in records[party]:
            v1.check(type(row) is dict, "malformed")
            v1.check("correlation_id" in row, "missing_constraint")
            v1.check(type(row["correlation_id"]) is str, "unsupported_scope")


class TypedComparison:
    """Validate before any alias lookup, within the same single-use read."""

    def __init__(self, raw, authority):
        self._bound = authority
        self._reader = history.Comparison(raw, authority)

    def observations(self):
        return self._reader.observations()

    def reconcile(self, rows, live, profile=history.PROFILE):
        entering = True

        @contextmanager
        def guarded():
            nonlocal entering
            with live() as state:
                if entering:
                    history.current(self._bound, state)
                    require_alias_types(rows)
                    entering = False
                yield state

        # The reader still spends the attempt before validation, checks the
        # profile and scope, then verifies live authority again at release.
        return self._reader.reconcile(rows, guarded if callable(live) else live, profile)
