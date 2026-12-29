"""Synthetic preflight for the separate device replay reader. No hardware code."""
from copy import deepcopy
import unittest

import device_replay as o


class Synthetic(unittest.TestCase):
    def test_expected_denominators(self):
        ordered = o.fixtures()
        self.assertEqual(len(ordered), 62)
        self.assertEqual(len(set(o.sha(o.wire(t)) for _, t, _ in ordered)), len(ordered))
        self.assertEqual(sum(w == 'complete' for _, _, w in ordered), 10)
        for _, s, _ in ordered:
            self.assertIs(s['simulation_only'], True)
            self.assertEqual(len(s['events']), 3)
            self.assertTrue(all(p['attempt'] == 1 for p in s['events']))
        rows = o.MATRIX
        accelerators = sum(n*2+m for _, _, n, m in rows)
        self.assertEqual((len(rows), accelerators, len(rows)*10+accelerators), (13, 306, 436))
        self.assertEqual(len(rows)*80+accelerators*14, 5324)

    def test_pair_and_recovery_pins(self):
        second = list(o.recoveries())
        self.assertEqual(o.sha(o.wire(o.fixtures())),
                         '49d597413a9ea682606532855de7811305f46e96602988ef86af1bddf3487f61')
        self.assertEqual(o.sha(o.wire(second)),
                         '6cd7bea39f73009cea3e09cb6fe4a882e936b94f7f1f205c3f55a4b29d4f8d63')
        self.assertEqual(len({o.sha(o.wire(s)) for _, s, _ in second}), 8)
        self.assertEqual([k for k, _, w in second if w['simulation_complete']], ['health'])
        for _, trace, want in second:
            self.assertFalse(want['dispatch_allowed'] or want['hardware_qualified'])
            final = trace['events'][-1]
            when = final.get('at_ms') if final['event'] == 'reap' else final['fresh']['at_ms']
            self.assertEqual(want['remaining_ms'], max(0, trace['until_ms']-when))
            self.assertEqual(want['first_denial'], 'worker_fault')

    def test_joint_identity(self):
        v = dict(**o.NO_DISPATCH, simulation_complete=False, denied='ambiguous')
        o.verify(o.scenario(), 'ambiguous', v, 2)
        for key, value in [('denied', 'invalid_trace'), ('hardware_qualified', 0),
                           ('dispatch_allowed', True), ('simulation_complete', True)]:
            with self.assertRaises(ValueError):
                o.verify(o.scenario(), 'ambiguous', {**v, key: value}, 2)
        with self.assertRaises(ValueError):
            o.verify(o.scenario(), 'ambiguous', v, False)

    def test_physical_reservation(self):
        claim = o.scenario('cpu', 0, 2, 'review')
        row = dict(**o.NO_DISPATCH, simulation_complete=True, plan=dict(backend='cpu', layers=0),
                   slots=2, logical_context=16384, physical_context_per_slot=32768, kv_floor_mib=2048,
                   caps_bytes={'resident': 13690208256, 'committed': 10200547328, 'local': 0},
                   attempts=1, exposed=True, cleanup_observed=True, remaining_ms=60, stale_callbacks=0,
                   first_denial=None, state='complete', latest_denial=None, first_fault=None)
        o.verify(claim, 'complete', row, 0)
        for k, bad in [('kv_floor_mib', 1024), ('physical_context_per_slot', 16384),
                       ('cleanup_observed', 1), ('remaining_ms', 61)]:
            with self.assertRaises(ValueError):
                o.verify(claim, 'complete', {**row, k: bad}, 0)
        for k in row['caps_bytes']:
            edited = deepcopy(row)
            edited['caps_bytes'][k] += 1
            with self.assertRaises(ValueError):
                o.verify(claim, 'complete', edited, 0)

    def test_threshold_pairs(self):
        by_key = {k: s for k, s, _ in o.examples()}
        one = by_key['remaining_1']['events'][1]['claim']
        none = by_key['remaining_0']['events'][1]['claim']
        self.assertEqual(one['charged']['local'], 2400*1048576-1)
        self.assertEqual(none['charged']['local'], 2400*1048576)
        for k in ('driver_free_mib', 'backend_free_mib', 'local_budget_mib'):
            self.assertEqual(one['measured']['view']['devices'][0][k],
                             none['measured']['view']['devices'][0][k]+1)


if __name__ == '__main__':
    unittest.main()
