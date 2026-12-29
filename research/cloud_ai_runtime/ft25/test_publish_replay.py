"""Check the complete measured public projections and deliberate identity faults."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from publish_replay import BASE, decode, validate
from prefix_times import run


class Projection(unittest.TestCase):
    def setUp(self):
        self.paths = [BASE / ('ft25_reference_' + order + '.json') for order in ('ab', 'ba')]

    def test_full_controls(self):
        for path in self.paths:
            self.assertGreater(validate(decode(path.read_bytes())), 0)
        result = run(self.paths)
        self.assertEqual(result['attempts'], 2)
        for data in result['cases'].values():
            self.assertEqual(len(data['matched']), 2)
            self.assertFalse(data['shorter_prefix'])

    def test_changed_or_new_identifiers(self):
        for fault in ('additional', 'pid', 'child', 'controller', 'mode', 'scope', 'role', 'string'):
            d = decode(self.paths[0].read_bytes())
            post = d['cases']['window']['two']['posts']
            if fault == 'additional':
                post[0]['unexpected_field'] = 42
            elif fault == 'pid':
                d['workers'][0]['pid'] += 1
            elif fault == 'child':
                next(p for p in post if 'cli' in p)['cli']['born_ticks'] += 1
            elif fault == 'controller':
                d['adapter']['executable'] = '0'*64
            elif fault == 'mode':
                d['adapter']['mode'] = 'pinned'
            elif fault == 'scope':
                d['workers'][0]['case'] = 'issuer'
            elif fault == 'role':
                post[1]['role'] = 'd1-2b'
            else:
                post[0]['role'] = 'test-only-new-value'
            with self.assertRaises((ValueError, KeyError), msg=fault):
                validate(d)
