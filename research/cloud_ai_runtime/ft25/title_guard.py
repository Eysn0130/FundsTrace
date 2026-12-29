"""Exact filename + LF + complete chunk for one separately registered synthetic Lite index."""
from contextlib import contextmanager

import kb_guard as old

NATIVE = 'ft25-lite-read/2'
TITLES = '2c15bfd234af99065832016178cd14704d60e12fdb1d710ee2c91a5341fc9134'


def material(lane, number):
    rows = old.expected(lane, number)
    if lane == 'lookup':
        return rows
    indexed = tuple(name+'\n'+text for name, text in old.INDEX)
    old.check(rows == tuple(t for _, t in old.INDEX) and old.proof(indexed) == TITLES
              and all(t and t == t.strip() for t in rows), 'unregistered carriers')
    return indexed


class Boundary(old.Boundary):
    """Retain the original grant, filename, document, order, query and raw-body proofs."""
    @contextmanager
    def authorized(self, lane, number, fresh):
        with super().authorized(lane, number, fresh):
            # No stripping or modification of the engine input. Only change the
            # expected ordered transport rows, before any caller receives control.
            self.current['rest'] = material(lane, number)
            yield

    def granted(self, grant):
        if not super().granted(grant):
            return False
        n = grant['delivered']
        return (type(n) is int and 0 <= n <= len(grant['material']) and
                grant['rest'] == material(grant['lane'], grant['number'])[n:])

    def __call__(self, role, path, params):
        g = self.current
        if self.granted(g) and not g['in_flight'] and role == 'embedding' and path == old.PATH:
            # At most one shape-only diagnostic. A mismatch still spends the original lease.
            try:
                old.envelope(params, g['rest'])
            except ValueError:
                value = params.get('input') if type(params) is dict else None
                rows = value if type(value) is list else [value]
                self.emit('shape', ordinal=g['number'], count=len(rows),
                          unexpected_fields=len(set(params)-{'input', 'encoding_format', 'model'})
                          if type(params) is dict else None,
                          complete=[tuple(x.count(s) for s in old.INPUTS) for x in rows[:3]
                                    if type(x) is str],
                          sizes=[len(x.encode()) for x in rows[:3] if type(x) is str])
        return super().__call__(role, path, params)
