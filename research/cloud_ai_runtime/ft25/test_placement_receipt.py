"""Read the measured AB receipt without executing a worker or replaying a response."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import reader_cost as costs
import paired_trials as paired

BASE = Path(__file__).resolve().parents[1]/'evidence'


class Observed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, signature = paired.read(BASE, 'topo_packed_ab')
        if signature != 'c3badddd01fdf1cf28822df259c5377efad2d8963594f593decdb62177bb16b3':
            raise ValueError('changed control')

    def test_mixed_site_coverage(self):
        row = costs.case(self.doc, 'issuer')
        self.assertEqual(row['native_reads'], 7)
        self.assertIsNone(row['gateway'])
        self.assertEqual(row['exceptions'], [row['final']])
        self.assertEqual(row['final']['measured_parser_ns'], 988258)
        self.assertEqual(row['final']['branch'], 'mixed_other_tool')
        self.assertIsNone(row['verified'])
        self.assertFalse(row['terminal'])
        self.assertEqual(row['recorded_adoptions'], 0)
        self.assertIsNone(row['measured_financial_write'])

    def test_return_and_proof_are_independent(self):
        row = costs.case(self.doc, 'window')
        self.assertEqual(row['native_reads'], 10)
        self.assertEqual(row['exceptions'], [])
        self.assertEqual(row['reason'], 'proof_failed')
        self.assertTrue(row['terminal'])
        self.assertIsNone(row['verified'])
        self.assertEqual(row['recorded_adoptions'], 0)
        self.assertEqual(row['final']['server']['new_tokens'], 4804)
        self.assertEqual(row['final']['server']['reused'], 0)

    def test_mutated_events(self):
        for mutate in (lambda x: x.pop(), lambda x: x.append(x[-1]), lambda x: x.reverse(),
                       lambda x: x[-1].update(wire_line=720), lambda x: x[-1].update(origin='gateway'),
                       lambda x: x[-1].update(response_sha256=x[-2]['response_sha256'])):
            changed = deepcopy(self.doc)
            mutate(changed['parser'])
            with self.assertRaises(ValueError):
                costs.case(changed, 'issuer')

    def test_cannot_borrow_consumer_timing(self):
        changed = deepcopy(self.doc)
        observed = changed['phases']['issuer']['chats'][-1]
        observed['response'] = changed['phases']['window']['chats'][-1]['response']
        with self.assertRaisesRegex(ValueError, 'exchange'):
            costs.case(changed, 'issuer')


if __name__ == '__main__':
    unittest.main()
