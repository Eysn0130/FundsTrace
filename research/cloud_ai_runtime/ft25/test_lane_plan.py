"""Scheduling and capacity expectations from the registered V9 workload."""
import unittest

import lane_plan as q


class Registration(unittest.TestCase):
    def test_controls_and_reversal(self):
        p = q.plan()
        a = 'serial paired13 barrier ahead unit two three'.split()
        self.assertEqual(p['positions'], [v+'_a' for v in a]+[v+'_b' for v in a[::-1]])
        self.assertEqual(p['offers_per_set'], 336)
        self.assertEqual((p['retries'], p['startup_ms'], p['deadline_ms']), (0, 120000, 180000))
        self.assertEqual((p['window'], p['slots_per_process'], p['output_tokens']), (8192, 1, 0))
        self.assertIs(p['cache'], False)
        self.assertIs(p['adoption_authority'], False)

    def test_whole_population(self):
        for name, width in [('development', 6), ('fresh', 3)]:
            waves = q.plan()['schedules'][name]
            self.assertEqual(sorted(i for w in waves for i in w), list(range(24)))
            self.assertEqual([len(w) for w in waves], [width]*(24//width))
            for first, second in zip(waves[::2], waves[1::2], strict=True):
                self.assertEqual([i+1 for i in first], second)
                self.assertEqual(len({i//2 for i in first}), width)
                self.assertTrue(all(i%2 == 0 for i in first))

    def test_individual_changes(self):
        profiles = q.plan()['profiles']
        self.assertEqual([v['concurrent_threads'] for v in profiles.values()], [4, 4, 4, 4, 2, 3, 4])
        self.assertEqual([v['reserve_mib'] for v in profiles.values()], [8192]*5+[11776, 15360])
        self.assertEqual(profiles['barrier'], dict(profiles['paired13'], supervisor='V9'))
        self.assertEqual(profiles['ahead'], dict(profiles['barrier'], wait_pair=False))
        self.assertEqual(profiles['unit'], dict(profiles['ahead'], d3=1, concurrent_threads=2))
        for prev, name in [('unit', 'two'), ('two', 'three')]:
            a, b = profiles[prev], profiles[name]
            self.assertEqual(b, dict(a, copies=a['copies']+1, concurrent_threads=a['concurrent_threads']+1,
                                     reserve_mib=a['reserve_mib']+3584))

    def test_bad_width_and_previous(self):
        for width in (True, 3.0, 0, 12, 1):
            with self.assertRaises(ValueError):
                q.waves(width)
        v = q.prior()
        self.assertEqual(v['observations'], 4)
        self.assertGreater(v['one_thread_d3_ms'], v['three_thread_d3_ms'])


if __name__ == '__main__':
    unittest.main()
