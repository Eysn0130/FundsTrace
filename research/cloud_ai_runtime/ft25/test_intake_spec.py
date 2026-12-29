"""Bind the V7 offer schedule to the two earlier public runs without feeding answers to a worker."""
from collections import Counter
import unittest

import intake_spec as spec
from worker import EMBED, decode, sha

PRIOR = 'f299ae50a145b07cfe014844da09f2ba819a5ccb426726522d500fee8a6923f9'
VECTORS = '9fefcad09aa4a71f6da5b88c63be39a7b428608172a7180fb991f80feaaf54a0'
REPLY = '2916489ea1b7c1c3e02800a87a2e82ea144642b5de0648eca308246019b66a02'
RANKS = '90d84d7fc2bd906c280f97bbd3ad8f5cbe690da42e43fb21c323e3787f4255b1'


class Demand(unittest.TestCase):
    def test_known_prior(self):
        raw = (spec.BASE/'evidence/mixed20.json').read_bytes()
        self.assertEqual(sha(raw), PRIOR)
        for arm in decode(raw):
            legs = [x for x in arm['receipts'] if x['lane'] in ('lookup', 'index')]
            self.assertEqual(len(legs), 6)
            for v in legs:
                self.assertEqual(v['input'], spec.REQUEST)
                self.assertEqual(v['vector_sha'], VECTORS)
                self.assertEqual(v['legs'][EMBED]['response'], REPLY)
                self.assertEqual(spec.digest(v['ranks']), RANKS)
                self.assertEqual([r[0] for r in v['ranks']], [0, 1, 2])
                self.assertEqual(v['legs'][EMBED]['input_counts'], [20, 19, 19, 28, 26, 26])

    def test_order_and_coverage(self):
        a, b = (spec.schedule(k) for k in ('ab', 'ba'))
        self.assertEqual(a[0], b[0])
        self.assertEqual([a[0]['owner'], a[0]['lane']], [13, 'lookup'])
        for data in (a, b):
            self.assertEqual([v['ticket'] for v in data], list(range(133)))
            self.assertEqual(set(v['request'] for v in data), {spec.REQUEST})
            self.assertEqual(len(set(v['binding'] for v in data)), 13)
            self.assertEqual(Counter(v['lane'] for v in data), {'index': 128, 'lookup': 5})
            self.assertEqual(set(v['budget_ms'] for v in data[1:129]), {600000})
            self.assertEqual(set(v['budget_ms'] for v in data[129:]), {240000})
            self.assertEqual(len(set(v['owner'] for v in data[129:])), 4)
        for start in list(range(1, 129, 8))+[129]:
            self.assertEqual([v['binding'] for v in a[start:start+8]],
                             [v['binding'] for v in reversed(b[start:start+8])])

    def test_invalid_and_oversized(self):
        self.assertLess(spec.commitment()['queued_payload_ceiling'], 32 << 20)
        self.assertEqual(len(decode(spec.request())['input']), 6)
        with self.assertRaises(ValueError):
            spec.schedule('other')
        for i in (False, 0, -1, True, 14):
            with self.assertRaises(ValueError):
                spec.owner(i)


if __name__ == '__main__':
    unittest.main()
