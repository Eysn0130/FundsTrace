"""Historical public shapes, synthetic process aliases and deliberate negative controls."""
from copy import deepcopy
import unittest

import session_public as s


class Contracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.serial = s.fixed('sessions.json', s.SHORT)['sessions_serial']
        cls.long = s.fixed('live_long.json', s.LONG)['live-ground4']

    def test_exact_request_per_client(self):
        base = dict(ranks=[[0, 1, 2], [1, 0, 2], [2, 0, 1]], vector_sha='1'*64)
        for row in self.serial['turns']:
            result = s.retrieval(row['case'], row['field'], base, live=False)
            self.assertEqual(result['request'], row['embedding']['request'])
        for row in self.long['events'][:2]:
            c = row['case']
            result = s.retrieval(c, 'shipment reference', base, live=True)
            self.assertEqual(result['request'], row['notices'][0]['request'])
            one = s.retrieval(c, 'shipment reference', base, live=False)
            self.assertNotEqual(one['request'], result['request'])
        with self.assertRaises(ValueError):
            s.retrieval(1, 'packing slip', base, live=True)

    def test_missing_rank_and_wrong_archive(self):
        for ranks in ([[0, 1, 2]], [[0, 1, 2]]*2+[[2, 2, 0]], [[1, 0, 2]]*3):
            with self.assertRaises(ValueError):
                s.retrieval(1, 'shipment reference', dict(ranks=ranks, vector_sha='6'*64), live=False)
        for invalid in (True, 3):
            with self.assertRaises(ValueError):
                s.authorized(invalid)

    def test_exact_evidence_even_across_similar_fields(self):
        first, second = self.long['events'][:2]
        old = first['proof']
        page = s.address(1, old['field'])
        self.assertTrue(s.citation(page, old)['citation_matched'])
        self.assertIsNone(s.citation(page, None))
        for change in (second['proof'], dict(byte_range=[1, 2]), dict(source_range=[1, 2]),
                       dict(verified=1), dict(lookup=second['proof']['lookup']), dict(answer_sha='7'*64)):
            with self.assertRaises(ValueError):
                s.citation(page, {**old, **change})
        wrong = {**old, 'answer_sha': '7'*64, 'verified': False}
        self.assertFalse(s.citation(page, wrong)['citation_matched'])

    def test_token_and_budget_control(self):
        for row in self.serial['turns']:
            for event in row['events']:
                self.assertEqual(s.content(event)['cache_n'], 0)
        raw = self.serial['turns'][0]['events'][0]
        for k, key, n in [('budget', 'reserved', 255), ('timings', 'cache_n', 1),
                          ('usage', 'prompt_tokens', 0), ('budget', 'window', 8192)]:
            trial = deepcopy(raw)
            trial[k][key] = n
            with self.assertRaises(ValueError):
                s.content(trial)

    def make_leg(self):
        who, _ = s.authorized(1)
        row = self.serial['turns'][0]
        wire = dict(**row['events'][0], pid=7)
        worker = {**self.serial['workers'][str(row['starts'][1])], 'pid': 7, 'birth': '41'}
        leg = dict(id=1, epoch=1, status='ok', reuse=False, rust_dispatch=True, generation=1,
                   worker=worker, request=wire['request'], response=wire['response'],
                   input_digest=wire['request'], ms=wire['ms'], queue_ms=1.,
                   elapsed_ms=wire['ms']+wire['preflight_ms']+4., scope_digest=s.binding(who))
        return leg, wire, who

    def test_generation_role_scope_and_replay(self):
        a, b, who = self.make_leg()
        book = s.Book()
        observed = book.record(a, b, who, s.QWEN)
        self.assertEqual(observed['response'], b['response'])
        self.assertNotIn('pid', book.read(1)[0])
        with self.assertRaises(ValueError):
            book.record(a, b, who, s.QWEN)
        for change in (dict(epoch=True), dict(reuse=True), dict(scope_digest=s.binding(s.authorized(2)[0])),
                       dict(generation=3), dict(request='9'*64), dict(status='stale'),
                       dict(elapsed_ms=1.0), dict(rust_dispatch=False)):
            with self.assertRaises(ValueError):
                s.Book().record({**a, **change}, b, who, s.QWEN)
        with self.assertRaises(ValueError):
            s.Book().record(a, b, who, s.EMBED)

    def test_zero_credit_for_missing_source(self):
        row = dict(ms=14., correct=False, knowledge=dict(rank_hits=3), proof=None, dispatches=[])
        got = s.metrics([row]*3, dict(meter=dict(arm_wall_ms=44., cpu_s=1.0)), 'serial', 'sessions')
        self.assertEqual([got['offered'], got['complete_ranks'], got['citations']], [3, 9, 0])
        self.assertEqual(got['correct_per_min'], 0)
        self.assertIsNone(got['cpu_s_per_correct'])


if __name__ == '__main__':
    unittest.main()
