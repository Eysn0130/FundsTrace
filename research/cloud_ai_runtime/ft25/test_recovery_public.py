"""Exercise the recovery observer on historical controls and process-free mutations only."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import recovery_public as r


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controls = r.fixed('resilience.json', r.OLD)
        cls.limits = r.fixed('limits.json', r.BOUNDARY)

    def replay(self, k, rows=None):
        base = self.controls[k]['rows']
        binary = base[-1]['footprint']['binary']
        with patch.object(r, 'SUPERVISOR', binary):
            return getattr(r, k)(rows if rows is not None else base, base)

    def boundary(self, k, rows=None):
        base = self.limits['limits_'+k]['rows']
        with patch.object(r, 'SUPERVISOR', base[-1]['footprint']['binary']):
            return r.limits(k, rows if rows is not None else base, self.limits)

    def test_reconciles_public_attempts(self):
        self.assertEqual([e['collected'] for e in self.replay('lifetime')['phases']], [2, 4])
        self.assertTrue(self.replay('circuit')['prior_bytes_equal'])
        self.assertEqual(sum(self.replay('faults')['counts'].values()), 27)

    def test_missing_children_and_corrupt_restart(self):
        for edit in (lambda a: a[0]['subreaped'].pop(), lambda a: a[-1].update(input='3'*64),
                     lambda a: a[-1].update(restart=1), lambda a: a[1]['workers'].pop()):
            case = deepcopy(self.controls['lifetime']['rows'])
            edit(case)
            with self.assertRaises(ValueError):
                self.replay('lifetime', case)

    def test_circuit_isolation(self):
        for edit in (lambda a: a[2].update(starts=6), lambda a: a[0]['outcome'].update(legs={}),
                     lambda a: a[-1]['worker'].update(params='5'*64),
                     lambda a: a[-1]['footprint'].update(binary='9'*64)):
            case = deepcopy(self.controls['circuit']['rows'])
            edit(case)
            with self.assertRaises(ValueError):
                self.replay('circuit', case)

    def test_denominator_and_refusal(self):
        for edit in (lambda a: a.pop(1), lambda a: a[0].update(status='ok', expected='ok'),
                     lambda a: a[1].update(generations=[1]), lambda a: a[-1]['status'].update(held=True),
                     lambda a: next(i for i in a if i.get('id') == 27).update(queue_ms=1)):
            case = deepcopy(self.controls['faults']['rows'])
            edit(case)
            with self.assertRaises(ValueError):
                self.replay('faults', case)

    def test_both_oversize_judges(self):
        prior = self.boundary('pair')
        self.assertEqual([v['http'] for v in prior['direct']], [500, 500])
        self.assertEqual(prior['refusal']['status'], 'contract_refused')
        rows = deepcopy(self.limits['limits_pair']['rows'])
        rows[1]['worker'].update(weight='8'*64)
        with self.assertRaises(ValueError):
            self.boundary('pair', rows)

    def test_foreground_revocation(self):
        self.assertEqual(self.boundary('chat')['interrupted']['status'], 'stale')
        self.assertEqual(self.boundary('review')['refusal']['status'], 'over_budget')
        rows = deepcopy(self.limits['limits_chat']['rows'])
        rows[1]['interrupted'].update(legs={})
        with self.assertRaises(ValueError):
            self.boundary('chat', rows)

    def test_no_implied_success(self):
        for status in ('contract_refused', 'over_budget', 'stale'):
            event = dict(status=status, id=1, completed_legs=0)
            self.assertEqual(r.failed(event, 1, [status]), dict(status=status))
            for update in (dict(completed_legs=1), dict(id=True), dict(status='ok'), dict(legs={})):
                with self.assertRaises(ValueError):
                    r.failed({**event, **update}, 1, [status])

    def test_every_vector_and_token_is_retained(self):
        counts = [20, 19, 19, 28, 26, 26]
        claims = [dict(batch=n, ranks=[[0, 2, 1], [1, 0, 2], [2, 0, 1]], sha=r.VECTORS,
                       tokens=[counts[i:i+n] for i in range(0, 6, n)]) for n in (1, 2, 6)]
        rows = claims+[dict(id=11, status='over_budget'), dict(id=12, status='over_budget'),
                       dict(footprint=dict(mode='serial2', binary=r.SUPERVISOR, samples=4, sampled_rss_kib=10))]
        self.assertTrue(all(t['prior_vectors_equal'] for t in r.limits('lookup', rows, {})['batches']))
        rows[0]['sha'] = '6'*64
        self.assertFalse(r.limits('lookup', rows, {})['batches'][0]['prior_vectors_equal'])
        rows[0]['ranks'][1] = [1, 1, 2]
        with self.assertRaises(ValueError):
            r.limits('lookup', rows, {})


if __name__ == '__main__':
    unittest.main()
