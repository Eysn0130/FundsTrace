"""Read the locked historical transcript hashes and probe refusal of invalid use."""
from copy import deepcopy
import unittest

import dialogue_public as r


class Chat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prior = r.previous()

    def test_full_previous_series(self):
        groups = []
        for k, arm in enumerate(self.prior):
            scoped = k in (1, 2)
            data = [r.observe(e, e, i, scoped, i > 0 and arm[i-1]['correct']) for i, e in enumerate(arm)]
            self.assertEqual(sum(t['permitted'] for t in data), 8*scoped)
            self.assertEqual(sum(t['correct'] for t in data), 12)
            self.assertEqual(len([t for t in data if t['phase'] == 'transition']), 3)
            groups.append(data)
        self.assertEqual(sum(x['cache_n'] for g in groups for x in g), 6264)

    def test_denied_scope_and_clock(self):
        for i, change in [(1, dict(epoch=2)), (1, dict(case=2)), (1, dict(session=6)),
                          (1, dict(reuse=False)), (9, dict(reuse=True)), (10, dict(reuse=1)),
                          (11, dict(epoch=1)), (0, dict(host_ms=240001)),
                          (3, dict(queue_ms=240000)), (1, dict(job=1))]:
            e = self.prior[1][i]
            with self.assertRaises(ValueError):
                r.observe({**e, **change}, e, i, True, True)

    def test_acknowledgment_and_accounting(self):
        e = self.prior[1][2]
        with self.assertRaises(ValueError):
            r.observe(e, e, 2, True, False)
        for field, key in (('timings', 'cache_n'), ('budget', 'rendered'),
                           ('budget', 'reserved'), ('usage', 'total_tokens')):
            copy = deepcopy(e)
            copy[field][key] += 1
            with self.assertRaises(ValueError):
                r.observe(copy, e, 2, True, True)

    def test_exact_prior_answer_and_small_tail(self):
        e = self.prior[0][9]
        observed = r.observe({**e, 'answer_sha': '6'*64, 'correct': False}, e, 9, False, True)
        self.assertFalse(observed['prior_answer_equal'])
        self.assertFalse(observed['correct'])
        self.assertIsNone(r.distribution(range(16))['p95'])
        self.assertEqual(r.distribution(range(1, 25))['p95'], 23)


if __name__ == '__main__':
    unittest.main()
