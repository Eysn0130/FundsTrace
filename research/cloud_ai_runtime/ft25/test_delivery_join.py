"""Public, read-only call/response binding tests using the registered M27 observations."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from delivery_join import BASE, REFERENCE, chain, correlation, decode, observation
from readback_v1 import POST


class Join(unittest.TestCase):
    def setUp(self):
        self.doc = decode((BASE / 'ft25_reference_ab.json').read_bytes())
        self.case = self.doc['cases']['window']
        self.run = self.case['two']
        self.tools = self.run['review']['tools']
        self.offered = {v['name'] for v in self.tools}
        self.source = dict(cases={'window': dict(request_sha256=self.case['request_sha256'],
            sources=self.case['source'], presentation=self.case['presentation'],
            two=dict(review=dict(offered=self.offered)))})

    def test_independent_outcomes(self):
        row = observation(self.doc, 'window', self.source, REFERENCE)
        self.assertIsNone(row['proposed'])
        self.assertIsNone(row['verified'])
        self.assertTrue(row['delivered'])
        self.assertTrue(row['terminal_match'])
        self.assertFalse(row['adopted'])
        self.assertIsNone(row['score'])
        self.assertEqual(row['answer'], {'status': 'withheld'})
        self.assertEqual(row['http_confirmed'], 8)
        self.assertNotEqual(row['correlation_id'], correlation(row['name'], REFERENCE, 'issuer'))

    def test_no_inference_from_digest_or_counter(self):
        self.run['review']['terminal']['verdict_sha256'] = 'b'*64
        with self.assertRaisesRegex(ValueError, 'unexamined'):
            observation(self.doc, 'window', self.source, REFERENCE)
        self.setUp()
        self.case['outcome']['product_review_counters']['review_tools_executed'] += 1
        with self.assertRaisesRegex(ValueError, 'counter'):
            observation(self.doc, 'window', self.source, REFERENCE)

    def test_wrong_call_or_mismatched_turn(self):
        for change in ('name', 'sequence', 'delivery_sent_s', 'turn', 'call_id_sha256'):
            self.setUp()
            self.tools[1][change] = self.tools[0][change] if change != 'name' else 'test_unavailable'
            with self.assertRaises(ValueError):
                chain(self.run, self.offered)

    def test_digest_changes_when_delivery_or_post_changes(self):
        old = chain(self.run, self.offered)
        for field in ('arguments_sha256', 'result_sha256', 'call_id_sha256', 'sha256'):
            self.setUp()
            target = self.tools[0] if field != 'sha256' else [
                v for v in self.run['posts'] if v['path'] == POST][2]
            target[field] = '1'*64
            self.assertNotEqual(chain(self.run, self.offered), old)

    def test_gateway_close_or_timeout_is_no_response(self):
        self.run['review']['terminal']['gateway_close'] = True
        with self.assertRaisesRegex(ValueError, 'terminal'):
            observation(self.doc, 'window', self.source, REFERENCE)
        self.setUp()
        self.run['posts'][-1]['stage_left_s'] = self.run['posts'][-1]['response']['after_s']
        with self.assertRaisesRegex(ValueError, 'deadline'):
            observation(self.doc, 'window', self.source, REFERENCE)
