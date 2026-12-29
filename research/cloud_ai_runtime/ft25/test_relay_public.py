"""Independent synthetic refusals, without live embedding credit."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import relay_public as p


def arm(i):
    spec = p.original.STEPS[i]
    legs = []
    for kind in ('source', 'query'):
        stale = bool(spec[-1] and kind == 'query')
        task = p.authority(spec, kind)
        legs.append(dict(kind=kind, request=p.sha(p.payload(spec, kind).encode()),
                         scope=p.binding(task['scope']), source=task['source'],
                         response='f'*64, delivered=None if stale else 'f'*64,
                         elapsed_ms=2, native_ms=1, queue_ms=.05, relay_ms=3,
                         worker=1, tokens=[1, 1, 1], negative=[401, 404, 403, 403, 502, 502],
                         wire_status=502 if stale else 200, withdrawn=stale,
                         summary=dict(count=5, failed=4+int(stale), inflight=0,
                                      embedding=3, wiki=1, dsh=1)))
    sources = p.corpus(spec[3])
    ranks = [] if spec[-1] else [sorted(range(3), key=lambda j: sources[j] != d) for d in p.DOCS]
    return dict(spec=spec, legs=legs, ranks=ranks,
                citations=[p.sha(sources[r[0]].encode()) for r in ranks])


class Projection(unittest.TestCase):
    def test_rebind_source_order_and_withdrawal(self):
        scopes = set()
        for i, spec in enumerate(p.original.STEPS):
            row = arm(i)
            self.assertEqual(p.validate_step(row, spec, set()), 0 if i == 4 else 3)
            scopes.update(z['scope'] for z in row['legs'])
        self.assertEqual(len(scopes), 10)
        self.assertNotEqual(arm(2)['legs'][0]['request'], arm(3)['legs'][0]['request'])

    def test_late_and_misbound(self):
        for key, value in [('delivered', 'f'*64), ('scope', 'e'*64), ('source', 'c'*64),
                           ('negative', [401, 404]), ('wire_status', 200), ('withdrawn', False),
                           ('queue_ms', 9), ('tokens', [1024, 1024, 1]), ('relay_ms', 240000)]:
            row = arm(4)
            row['legs'][1][key] = value
            with self.assertRaises(ValueError, msg=key):
                p.validate_step(row, p.original.STEPS[4], set())

    def test_missing_wrong_and_reordered(self):
        for key in ('missing', 'wrong', 'reordered', 'rivals', 'unverified'):
            row = arm(0)
            if key == 'missing':
                row['legs'].pop()
            elif key == 'wrong':
                row['citations'].reverse()
            elif key == 'reordered':
                row['legs'].reverse()
            elif key == 'rivals':
                row['ranks'][0] = [0, 1, 1]
            else:
                row['legs'][1]['summary']['inflight'] = 1
            with self.assertRaises(ValueError, msg=key):
                p.validate_step(row, p.original.STEPS[0], set())

    def test_source_pin(self):
        pins = p.required()
        self.assertEqual(pins['ft-lab'], p.PINNED)
        self.assertEqual(pins['relay_v5.py'], p.pin(Path(__file__).with_name('relay_v5.py')))


if __name__ == '__main__':
    unittest.main()
