"""No success allowance for partial bodies. Inputs are synthetic counters only."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from rejected import cutoff, LIMIT, POST, Q


class Cut(unittest.TestCase):
    def setUp(self):
        self.send = dict(seq=7, path=POST, role=Q, t=6, size=7, sha256='2'*64,
                         has_tools=True, schema=False, stream=True, cli={}, stage_left_s=180,
                         overall_left_s=1000)
        self.header = dict(seq=7, t=7, chunked=True, status=200)
        self.reply = dict(seq=7, t=9, after_s=3, deltas={}, size=LIMIT+1,
                          chunk_bytes=LIMIT+1, sha256='3'*64, chunk_digest='3'*64,
                          error=None, overall_left_s=997)
        self.wire = dict(path=POST, bytes=7, sha256='2'*64, sent_s=4)

    def observe(self):
        return cutoff(self.send, self.header, self.reply, self.wire, 2)

    def test_bounded_prefix(self):
        response = self.observe()['response']
        self.assertNotIn('done', response)
        self.assertNotIn('timings', response)
        self.assertEqual(response['size'], LIMIT+1)

    def test_not_a_generic_exception(self):
        for changed in (dict(done=True), dict(size=LIMIT), dict(chunk_bytes=LIMIT),
                        dict(error='timeout'), dict(after_s=180), dict(seq=8),
                        dict(done=False), dict(usage={}), dict(finish='stop'), dict(timings={}),
                        dict(overall_left_s=900), dict(after_s=4),
                        dict(chunk_digest='4'*64), dict(overall_left_s=0)):
            self.setUp()
            self.reply.update(changed)
            with self.assertRaises(ValueError):
                self.observe()
        self.setUp()
        self.wire['sha256'] = '4'*64
        with self.assertRaises(ValueError):
            self.observe()

    def test_different_stream_or_response_contract(self):
        for changed in (dict(has_tools=False), dict(reasoning_budget_tokens=10),
                        dict(schema=True), dict(stream=False)):
            self.setUp()
            self.send.update(changed)
            with self.assertRaises(ValueError):
                self.observe()


class RejectedReceipt(unittest.TestCase):
    def setUp(self):
        from publish_cut import BASE, decode, inspect
        self.inspect = inspect
        self.data = decode((BASE / 'ft25_pinned_ab_cut.json').read_bytes())
        self.row = self.data['cases']['window']
        self.end = self.row['two']['posts'][-1]['response']

    def test_unusable_partial(self):
        self.assertGreater(self.inspect(self.data), 0)
        self.assertNotIn('sha256', self.end)
        self.assertFalse(self.data['eligible_for_speedup'])

    def test_reject_conversion_or_private_fields(self):
        for key, value in [('sha256', 'a'*64), ('prefix_sha256', 'a'*64),
                           ('unpublished', 1), ('error', 'unregistered'), ('done', True),
                           ('timings', {}), ('usage', {}), ('size', LIMIT), ('finish', 'stop')]:
            self.setUp()
            self.end[key] = value
            with self.assertRaises(ValueError):
                self.inspect(self.data)

    def test_no_promotion(self):
        for section, field, value in [('root', 'eligible_for_speedup', True),
                                     ('cutoff', 'complete_body', True),
                                     ('outcome', 'gate_passed', True),
                                     ('outcome', 'complete_investigation', True),
                                     ('case', 'adoptions', 1), ('case', 'score', 0)]:
            self.setUp()
            target = {'root': self.data, 'case': self.row, **self.row}[section]
            target[field] = value
            with self.assertRaises(ValueError):
                self.inspect(self.data)
