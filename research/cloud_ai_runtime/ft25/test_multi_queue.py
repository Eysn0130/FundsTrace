"""Use only the public M21 pair as a prior. No live queues or inference."""
from copy import deepcopy
import unittest

import multi_queue as q


class Mixed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.b = q.reference()
        cls.fixed = q.profiles((cls.a, cls.b))

    def observe(self, row):
        return q.observe(row, self.a, self.fixed)

    def test_performance_and_correctness_are_distinct(self):
        a, b = [self.observe(x) for x in (self.a, self.b)]
        for arm, starts in ((a, 8), (b, 5)):
            summary = q.summary([arm])
            self.assertEqual(sum(summary['launches'].values()), starts)
            self.assertEqual(summary['offers'], 12)
            self.assertEqual(summary['correct'], 11)
            self.assertEqual(summary['lanes']['pair']['correct'], 1)
            self.assertIsNone(summary['lanes']['chat']['first_ms']['p95'])
            self.assertEqual(arm['eligible_skips'], 1)
        changes = q.compare(a, b)
        self.assertEqual(changes[q.QWEN+'_response_changes'], 4)
        self.assertEqual(sum(changes.values()), 4)
        self.assertEqual([x['pressure']['max'] for x in (a, b)], [0, 1229])

    def test_changed_offers_and_unproved_legs(self):
        for mutate in (
                lambda d: d['receipts'].reverse(),
                lambda d: d['receipts'].pop(),
                lambda d: d['receipts'][0].update(issuer='0'*64),
                lambda d: d['receipts'][0].update(input='0'*64),
                lambda d: d['receipts'][0].update(rust_dispatch=1),
                lambda d: d['receipts'][0].update(status='timeout'),
                lambda d: d['receipts'][0]['legs'][q.QWEN].update(generation=2),
                lambda d: d['receipts'][0]['legs'][q.QWEN]['timings'].update(cache_n=1),
                lambda d: d['receipts'][1].update(released_ms=0),
                lambda d: d['receipts'][1]['legs'][q.EMBED]['input_counts'].pop(),
                lambda d: d['receipts'][6]['legs'].pop(q.FIRST[0]),
                lambda d: d.update(wrong_or_missing=[])):
            bad = deepcopy(self.b)
            mutate(bad)
            with self.assertRaises(ValueError):
                self.observe(bad)

    def test_worker_and_fairness(self):
        for mutate in (
                lambda d: d['workers']['1'].update(slots=True),
                lambda d: d['workers']['1'].update(params='f'*64),
                lambda d: d['workers']['1'].update(birth=d['workers']['2']['birth'],
                                                  pid=d['workers']['2']['pid']),
                lambda d: d['pin']['code'].update(extra='e'*64),
                lambda d: d['pin']['meter'].update(survivors=1),
                lambda d: d['pin']['memory_events'].update(oom_kill=1),
                lambda d: d['fairness'].update(jain=0.5)):
            bad = deepcopy(self.b)
            mutate(bad)
            with self.assertRaises(ValueError):
                self.observe(bad)

    def test_response_and_answer_independent(self):
        a, b = [self.observe(x) for x in (self.a, self.b)]
        b['rows'][2]['answer'] = 'e'*64
        self.assertEqual(q.compare(a, b)['answer_changes'], 1)
        b['rows'][2]['request'] = 'b'*64
        with self.assertRaises(ValueError):
            q.compare(a, b)

    def test_no_process_or_epoch_identifiers(self):
        def keys(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    yield k
                    yield from keys(v)
            elif isinstance(x, list):
                for v in x:
                    yield from keys(v)
        for report in (self.observe(self.a), self.observe(self.b)):
            self.assertFalse({'pid', 'start_ns', 'end_ns', 'birth', 'session', 'port', 'issuer',
                              'native', 'epoch', 'ranks'} & set(keys(report)))


if __name__ == '__main__':
    unittest.main()
