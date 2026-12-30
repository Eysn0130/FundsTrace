"""Timing readback boundary controls. The frozen timing test remains untouched."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cpu_charge as audit
from cpu_replay import artifact
from test_lane_readback import example
from lane_verify import recompute


class Charges(unittest.TestCase):
    def test_nearest(self):
        for n, expected in ((0,0),(1,0),(2,1),(3,2),(4,2),(5,2),(6,3)):
            self.assertEqual(audit.nearest(n,2),expected)
        for n,d in ((True,1),(1,False),(1,0),(-1,2),(1.0,4)):
            with self.assertRaises(ValueError):
                audit.nearest(n,d)
        with self.assertRaises(ValueError):
            audit.compare(1.25,5,4,1000)
        audit.compare(Decimal('1.25'),5,4,1000)

    def test_one_microsecond_boundary(self):
        # New local copies of the existing public unit fixture. No measured input.
        with TemporaryDirectory() as temp:
            fixture, spec = example(Path(temp).resolve())
        for value, a, b, exact in (
            (30_366_499, 17430.366, 17430.366, 17_430_366),
            (30_366_500, 17430.367, 17430.366, 17_430_366),
            (30_366_501, 17430.367, 17430.367, 17_430_367),
        ):
            x = deepcopy(fixture)
            for row in x['positions']:
                row['readback_ns'] = value//2 + int(row['position'].endswith('_b'))*(value%2)
            result = recompute(x,spec)
            for k, entry in result['modes'].items():
                self.assertEqual(entry['charged_ms'],a)
                self.assertEqual(round(17400+entry['readback_ms'],3),b)
                total = sum(audit.charge_ns(row,spec['prep_ns']) for row in x['positions']
                            if row['position'] in (k+'_a',k+'_b'))
                self.assertEqual(total,17_400_000_000+value)
                self.assertEqual(audit.nearest(total,1000),exact)

    def test_all_public_visits(self):
        out = audit.audit()['observations']
        self.assertEqual(tuple(out),audit.STUDIES)
        self.assertEqual(sum(v['visits'] for s in out.values() for v in s.values()),42)

    def test_drift_is_a_refusal(self):
        def read(key):
            return json.loads(artifact(key).read_bytes(),parse_float=Decimal)
        d = read('pin_development')
        spec = read('pin_development_frozen')
        for change in (
            lambda x:x['positions'][0].update(collection_ns=True),
            lambda x:x['positions'][0].update(readback_ns=0),
            lambda x:x['positions'].reverse(),
            lambda x:x['positions'].pop(),
            lambda x:x['summary']['modes']['serial'].update(both_correct=0),
            lambda x:x['summary']['modes']['serial'].update(rates_per_visit=[]),
            lambda x:x['summary']['modes']['serial'].update(charged_ms=Decimal('510.853')),
            lambda x:x['summary']['modes']['serial'].update(
                charged_ms=x['summary']['modes']['serial']['charged_ms']+Decimal('0.001')),
            lambda x:x['summary']['modes']['serial'].update(
                both_correct_per_min=x['summary']['modes']['serial']['both_correct_per_min']
                -Decimal('0.000001')),
        ):
            bad=deepcopy(d)
            change(bad)
            with self.assertRaises(ValueError):
                audit.inspect(bad,spec)


if __name__=='__main__':
    unittest.main()
