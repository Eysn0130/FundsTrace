"""Independent synthetic controls. No model calls or measured throughput."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import lookup_box as b
import lookup_v6 as r


def example():
    data = [dict(index=i, object='embedding', embedding=[1, i]+[0]*1022) for i in range(3)]
    return dict(data=data, model=r.EMBED, object='list', usage=dict(prompt_tokens=6, total_tokens=6))


class Lookup(unittest.TestCase):
    def test_frozen(self):
        for arm in b.ORDERS:
            p = b.inputs(arm, 'a'*64)
            self.assertEqual(set(p), {'mode', 'binary', 'documents', 'groups', 'order'})
            self.assertEqual(p['order'][-1], 25)
            self.assertEqual(len(set(t for v in p['groups'] for t in v)), 75)
            self.assertEqual(p['order'][0], 1 if arm.endswith('ab') else 24)
            self.assertEqual(r.seal(p['groups']), b.commitment()['questions'])
        for arm, controller in [('other', 'a'*64), ('single_ab', '0'), ('packed_ba', 'Z'*64)]:
            with self.assertRaises(ValueError):
                b.inputs(arm, controller)

    def test_lexical_rows_and_count(self):
        original = r.encode(example())
        alt = original.replace('[1,0,', '[1.000,0,', 1)
        p, v = r.inspect(original, [1, 2, 3], b.DOCS, 0)
        q, w = r.inspect(alt, [1, 2, 3], b.DOCS, 0)
        self.assertEqual(v, w)
        self.assertEqual(p[1:], q[1:])
        self.assertNotEqual(p[0]['vector_sha256'], q[0]['vector_sha256'])
        for counts in [[1, 2], [1, 2, 4], [0, 2, 4], [True, 2, 3]]:
            with self.assertRaises(ValueError):
                r.inspect(original, counts, b.DOCS, 0)

    def test_shape_order_and_model(self):
        changes = [dict(index=2), dict(embedding=[1]), dict(embedding=[0]*1024),
                   dict(object='tool'), dict(embedding=['3']*1024)]
        for patch in changes:
            obj = example()
            obj['data'][1].update(**patch)
            with self.assertRaises(ValueError):
                r.inspect(r.encode(obj), [1, 2, 3], b.DOCS, 0)
        with self.assertRaises(ValueError):
            r.inspect(r.encode(dict(example(), model='different')), [1, 2, 3], b.DOCS, 0)

    def test_ambiguity_refused(self):
        docs = ['a', 'b', 'c']
        points = [[1, 0], [0, 1], [-1, 0]]
        observed = r.readback(docs, points, [[4, 1], [1, 4], [-4, 1]])
        self.assertEqual(observed['ranks'], [[0, 1, 2], [1, 0, 2], [2, 1, 0]])
        self.assertEqual(observed['citations'], [r.sha(d.encode()) for d in docs])
        with self.assertRaises(ValueError):
            r.readback(docs, points, points)

    def test_issuance_binds_mode_controller_and_inputs(self):
        hello = dict(boot='a'*64, binary='b'*64)
        old = r.CLOCK
        try:
            r.CLOCK = lambda: 10**9
            def grant(mode='single', boot=hello, plan=('first',)):
                return r.register(mode, boot, 'c'*64, 'd'*64, b.DOCS, plan)['binding']['permission']
            self.assertEqual(grant(), grant(boot=deepcopy(hello)))
            self.assertEqual(len({grant(), grant('packed'), grant(boot=dict(hello, boot='e'*64)),
                                  grant(plan=('next',)), grant(boot=dict(hello, binary='f'*64))}), 5)
        finally:
            r.CLOCK = old


if __name__ == '__main__':
    unittest.main()
