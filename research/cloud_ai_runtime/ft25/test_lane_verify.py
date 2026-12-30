"""Synthetic rejection and timing tests. These are never counted as completed inference."""
import unittest
from copy import deepcopy

import lane_verify as v
import lane_results as r
from worker import FIRST


def sample(serial):
    rows = []
    for _ in range(4):
        for i in range(6):
            start = 100*i
            rows.append([start+80,start+90,i+1,start+5,start+45,start+50 if serial else start+6,
                         start+70,2,40,90,0 if serial else None,0 if serial else start,0 if serial else start])
    return rows


def judgment(choice='a'):
    return dict(choice=choice, probabilities={'a': float(choice=='a'), 'b': float(choice=='b'), 'unknown': 0.0},
                ok=choice == 'a', tokens=21, digest='a'*64 if choice == 'a' else 'b'*64, confidence=1)


class Timing(unittest.TestCase):
    def test_frozen_history(self):
        old = v.historical()
        self.assertEqual(old['both'],14)
        control = dict(position='serial_a',
                       quality=dict(both=14, correct=old['correct'], role_response_order=old['roles']))
        self.assertIsNone(v.compare_history([control],dict(family='fresh')))
        self.assertEqual(v.compare_history([control],dict(family='development'))['exact'],
                         {'serial_a':[True,True]})
        control['quality']['both'] -= 1
        with self.assertRaises(ValueError):
            v.compare_history([control],dict(family='development'))

    def test_three_widths(self):
        for mode in ('serial', 'barrier', 'ahead'):
            entries = v.validate_time(sample(mode == 'serial'),mode,6)
            self.assertEqual(sum(row['cold'] for row in entries),6)
            spans = v.concurrency(entries,6)
            self.assertEqual(spans['same_pair_overlaps'],0 if mode == 'serial' else 24)
            self.assertEqual(spans['distinct_owners_ms'],0)
        with self.assertRaises(ValueError):
            v.validate_time(sample(False), 'unit', 3)

    def test_denied_time_or_slot(self):
        for field, bad in (('rank',2), ('d1_end',4), ('d3_end',3), ('queue',None), ('verified',180000000000),
                           ('d3_generation',3), ('d1_tokens',8193), ('received',True), ('d3_begin',23)):
            rows = sample(True)
            rows[0][v.ORDER.index(field)] = bad
            with self.assertRaises(ValueError):
                v.validate_time(rows, 'serial', 6)
        for length in (0, 23, 25):
            with self.assertRaises(ValueError):
                v.validate_time([sample(True)[0]]*length,'serial',6)

    def test_distinct_owner_overlap(self):
        raw = sample(False)
        raw[1][3:5] = [55,101]
        raw[1][11] = 52
        rows = v.validate_time(raw, 'ahead', 6)
        self.assertEqual(v.concurrency(rows,6)['simultaneous_calls'],2)
        with self.assertRaises(ValueError):
            v.validate_time(raw, 'barrier',6)
        raw[1][11] = 1
        with self.assertRaises(ValueError):
            v.validate_time(raw, 'ahead',6)

    def test_nearest_rank(self):
        self.assertIsNone(v.distribution([]))
        self.assertIsNone(v.distribution(range(19))['p95'])
        self.assertEqual(v.distribution(i*v.MS for i in range(1,21)),
                         dict(n=20, p50=10, p95=19, maximum=20))

    def test_all_comparisons(self):
        pairs = v.pairs()
        self.assertEqual(len(set(pairs)), len(pairs))
        self.assertTrue(all(('serial_a', name) in pairs for name in v.plan()['positions'][1:]))
        for step, after in zip(v.PROFILES, v.PROFILES[1:]):
            for suffix in ('_a','_b'):
                self.assertIn((step+suffix, after+suffix), pairs)

    def test_drift(self):
        votes = [[judgment(), judgment()] for _ in range(24)]
        changed = deepcopy(votes)
        changed[3] = [judgment('b'), judgment('b')]
        oracle = [{'answer':'a'}]*24
        before = dict(quality=r.quality(votes, oracle))
        after = dict(quality=r.quality(changed, oracle))
        v.validate_quality(after['quality'], dict(abstention_packets=0))
        self.assertTrue(v.validate_change(r.changes(votes,votes), before, before))
        diff = r.changes(votes, changed)
        self.assertFalse(v.validate_change(diff, before, after))
        self.assertEqual(diff['lost'],1)
        for role in FIRST:
            self.assertEqual(diff['roles'][role]['choice'],1)
        diff['lost'] = 0
        with self.assertRaises(ValueError):
            v.validate_change(diff, before, after)

    def test_abstain_is_not_a_proposal(self):
        votes = [[judgment(), judgment()] for _ in range(24)]
        unknown = dict(choice='unknown', probabilities={'a':0.0, 'unknown':1.0}, tokens=3,
                       digest='c'*64, ok=True, confidence=1)
        votes[0] = [unknown, unknown]
        votes[1] = [dict(judgment(),ok=False)]*2
        labels = [{'answer':'unknown'}]*2+[{'answer':'a'}]*22
        q = r.quality(votes, labels)
        v.validate_quality(q, dict(abstention_packets=2))
        self.assertEqual(q['both_unknown'],1)
        for route in q['thresholds'].values():
            self.assertEqual(route['verified_proposals'],22)
            self.assertEqual(route['mandatory_errors'],1)
            self.assertEqual(route['counts']['abstain'],1)


if __name__ == '__main__':
    unittest.main()
