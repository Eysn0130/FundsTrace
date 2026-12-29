"""Publication controls only. These never open a capture or a generated panel."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import panel_public as reader


def shape():
    groups = reader.holdout.cohorts(3)
    return dict(version=2, development=False, head='a'*40, code={}, inputs='b'*64, oracle='c'*64,
                commitment='d'*64, prepare_ms=1, blocks=3, packets=72, groups=groups,
                slices=[reader.sha(bytes([n])) for n in range(10)], arms=reader.holdout.schedule(groups))


def balances():
    return dict(tasks={'trace': 2, 'mirror': 1}, original_records=15, packets=6,
                unknown_required=2, counts={'EUR': 9, 'JPY': 6},
                minor_units={'EUR': '9007199254740993', 'JPY': '1'})


class Reader(unittest.TestCase):
    def test_frozen_shape(self):
        s = shape()
        reader.fixed(s)
        self.assertEqual(len(s['arms']), 80)
        self.assertEqual(sum(x['length'] for x in s['arms']), 576)
        for patch in [dict(seed='withhold'), dict(other='withhold'), dict(blocks=True),
                      dict(version=2.0), dict(packets=36), dict(development=0),
                      dict(arms=s['arms'][::-1]), dict(groups=s['groups'][:-1]),
                      dict(oracle=None), dict(slices=['a'*64]*10)]:
            with self.assertRaises((TypeError, ValueError)):
                reader.fixed(dict(s, **patch))

    def test_arm_id_and_order(self):
        for field, value in [('visit', False), ('start', 2), ('mode', 'other'), ('length', 5)]:
            s = shape()
            s['arms'][0][field] = value
            with self.assertRaises(ValueError):
                reader.fixed(s)

    def test_exact_amounts(self):
        d = dict(frozen={'packets': 6}, original=balances())
        got = reader.originals(d)
        self.assertEqual(got['currencies']['EUR']['amount'], '9007199254740993')
        self.assertEqual(got['currencies']['JPY'], dict(amount='1', scale=2, unit='minor', count=6))
        for value in [float(2**53), 1, True, None, '1.2', '001', '1e4', '-0', '1\n']:
            other = deepcopy(d)
            other['original']['minor_units']['EUR'] = value
            with self.assertRaises(ValueError):
                reader.originals(other)

    def test_no_currency_or_reversal_drop(self):
        for patch in [dict(counts={'EUR': 15}), dict(unknown_required=1), dict(packets=5),
                      dict(original_records=14), dict(tasks={'trace': 5}), dict(tasks={'unknown': 3})]:
            with self.assertRaises(ValueError):
                reader.originals(dict(frozen={'packets': 6}, original=dict(balances(), **patch)))

    def test_no_prose_in_numeric_results(self):
        self.assertTrue(reader.numeric(dict(metrics=[None, 0, -1.1])))
        for v in [True, 'data', float('inf'), float('nan')]:
            self.assertFalse(reader.numeric(dict(extra=[v])))

    def test_worker_bindings(self):
        profiles = {k: [reader.worker_profile(role, threads) for role, threads in
                        zip(reader.FIRST, n, strict=True)] for k, n in reader.THREADS.items()}
        self.assertEqual(profiles['control'], profiles['serial'])
        self.assertNotEqual(profiles['paired'], profiles['paired13'])
        for data in profiles.values():
            self.assertEqual([w['weight'] for w in data], list(reader.WEIGHTS.values()))
            self.assertEqual(len({w['server'] for w in data}), 1)


if __name__ == '__main__':
    unittest.main()
