"""Checks on public accounting only, no model data."""
import unittest

import panel_tree as t


def example():
    modes = list(t.THREADS)
    order = modes + modes[::-1]
    rows = []
    for i, mode in enumerate(order):
        tree = dict.fromkeys(t.METER, 0)
        tree.update(cpu_s=10+i, samples=5, arm_wall_ms=4000, sampled_tree_kib=3400000,
                    sampled_servers_kib=3000000, sampled_anon_kib=1000000)
        rows.append(dict(meter=tree, workers=[{'role': k} for k in t.FIRST], chain=str(i+1)*64))
    v = dict(runs=2, packets=12, cpu_s=0.003, both_correct=6, by_kind_correct={'trace': 6},
             routes={'weak': 12}, max_tree_kib=3400000, verified_proposals=0, adoptions=0)
    profiles = {m: {r: t.worker_profile(r, n) for r, n in zip(t.FIRST, th, strict=True)}
                for m, th in t.THREADS.items()}
    return dict(modes={m: dict(v) for m in modes}, receipts=rows, profiles=profiles, chain=rows[-1]['chain'],
                development=True, version='ft25-panel-cost/1', candidate=t.M22, supervisor=t.SUPERVISOR)


class Accounting(unittest.TestCase):
    def test_both_orders(self):
        for v in t.costs(example()).values():
            self.assertEqual(v['outer_s'], 0.003)
            self.assertEqual(v['waited_child_s'], 27)
            self.assertEqual(v['child_s_per_both_correct'], 4.5)
            self.assertIsNone(v['child_s_per_proposal_verified'])
            self.assertIsNone(v['child_total_s_vs_control'])

    def test_invalid(self):
        for key, value in (('cpu_s', True), ('cpu_s', 0), ('cpu_s', float('inf')),
                           ('survivors', 1), ('exit', 1), ('sampled_servers_kib', 0)):
            x = example()
            x['receipts'][1]['meter'][key] = value
            with self.assertRaises(ValueError):
                t.costs(x)

    def test_dropped_or_duplicate(self):
        for k in (0, 1, 2):
            x = example()
            if k == 0:
                x['receipts'].pop()
            elif k == 1:
                x['receipts'][1] = x['receipts'][0]
            else:
                x['modes']['control']['packets'] = 11
            with self.assertRaises(ValueError):
                t.costs(x)

    def test_ten_whole_blocks(self):
        self.assertEqual(t.interval([-1.25]*10), {'delta': -12.5, 'lo95': -12.5, 'hi95': -12.5})


if __name__ == '__main__':
    unittest.main()
