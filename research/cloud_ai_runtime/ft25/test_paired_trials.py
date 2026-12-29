"""Mutation checks on already published controls. No predictions or substituted arms."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import paired_trials as p

BASE = p.cut_trial.public.BASE


class Pairs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref, cls.sha = p.read(BASE, p.MIXED[0])

    def test_ignore_no_mismatches_after_first_divergence(self):
        # Report the common beginning only, even if a later POST agrees.
        rhs = deepcopy(self.ref)
        q = rhs['cases']['window']['two']
        q['posts'][7]['sha256'] = '0'*64
        q['review']['tools'][1]['call_id_sha256'] = '1'*64
        result = p.compare(self.ref, rhs, 'window')
        self.assertEqual(result['posts']['first_different'], 8)
        self.assertEqual(result['tools']['first_different'], 2)
        self.assertIsNone(result['evidence']['first_different'])
        self.assertTrue(result['exact_final_request'])
        q['review']['tools'][3]['result_sha256'] = '2'*64
        self.assertEqual(p.compare(self.ref, rhs, 'window')['evidence']['first_different'], 4)

    def test_cut_never_response_equal(self):
        # Even a self-comparison cannot equate a prefix with a full body.
        path = BASE/'ft25_pinned_ab_cut.json'
        self.assertEqual(p.sha(path.read_bytes()), p.cut_trial.M38)
        cut = p.decode(path.read_bytes())
        result = p.compare(cut, cut, 'window')
        self.assertEqual(result['common_chat_requests'], 9)
        self.assertEqual(result['matched_responses']['matched'], 8)
        self.assertIsNone(result['exact_final_response'])
        self.assertTrue(result['exact_final_request'])

    def test_unknown_remains_unknown(self):
        a = p.state(self.ref, 'window', self.sha)
        b = p.state(self.ref, 'issuer', self.sha)
        self.assertIsNone(a['proposed'])
        self.assertIs(b['proposed'], False)
        self.assertIsNone(a['verified'])
        self.assertIsNone(b['verified'])
        self.assertEqual((b['http_confirmed'], b['forwarded'], b['refused']), (6, 5, 1))
        self.assertFalse(a['adopted'] or b['adopted'])
        self.assertNotEqual(a['correlation_id'], b['correlation_id'])
        self.assertNotEqual(a['d1_same_worker'], b['d1_same_worker'])
        self.assertEqual(len(a['first_ms']), 3)

    def test_no_alias_across_controls(self):
        with self.assertRaises(ValueError):
            p.match(self.ref, self.ref)
        for key in ('code', 'pins', 'server', 'weights', 'order', 'procedure'):
            with self.assertRaisesRegex(ValueError, 'different workload'):
                p.match(self.ref, dict(self.ref, name=p.MIXED[1], **{key: None}))
        with self.assertRaisesRegex(ValueError, 'wrong intervention'):
            p.match(self.ref, dict(self.ref, name=p.MIXED[1]))
        for key in ('request_bytes', 'request_sha256', 'source', 'presentation'):
            other = deepcopy(self.ref)
            other['cases']['issuer'][key] = None
            with self.assertRaisesRegex(ValueError, 'different material'):
                p.compare(self.ref, other, 'issuer')

    def test_missing_or_duplicate_direction(self):
        for entries in ([], [self.ref], [self.ref, self.ref]):
            with self.assertRaisesRegex(ValueError, 'order coverage'):
                p.group(entries)
        with self.assertRaisesRegex(ValueError, 'unbound observation'):
            p.observation(self.ref, '9'*64, {})

    def test_published_file_cannot_be_replaced(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/('ft25_'+self.ref['name']+'.json')
            with self.assertRaises(FileNotFoundError):
                p.read(path.parent, self.ref['name'])
            path.write_bytes((p.encode(self.ref)+'\n ').encode())
            with self.assertRaisesRegex(ValueError, 'archive identity'):
                p.read(path.parent, self.ref['name'])


    def test_nearest_rank_and_unsupported_tail(self):
        self.assertEqual(p.sample([4, 3, 2, 1]), dict(n=4, p50=2, maximum=4, p95=None))
        self.assertIsNone(p.sample(range(19))['p95'])
        self.assertEqual(p.sample(range(20, 0, -1)), dict(n=20, p50=10, maximum=20, p95=19))
        self.assertEqual(p.sample(range(1, 22))['p95'], 20)

    def test_full_mixed_coverage(self):
        arms = [p.read(BASE, name)[0] for name in p.MIXED]
        self.assertEqual(len({p.RECEIPTS[r['name']][1] for r in arms}), 4)
        self.assertEqual(len({p.correlation(r['name'], r['checkout'], k)
                              for r in arms for k in r['order']}), 8)
        for a, b in [(arms[0], arms[1]), (arms[3], arms[2])]:
            delta = p.match(a, b)
            self.assertEqual(len(delta['cases']), 2)
            self.assertTrue(all(row['first_equal'] for row in delta['cases']))
            self.assertEqual([p.foreground(x)['launches'] for x in (a, b)], [4, 2])
            for x in (a, b):
                front = p.foreground(x)
                self.assertEqual((front['correct'], front['citations'], front['rank_hits']), (2, 2, 6))
                for k in x['order']:
                    row = p.state(x, k, p.RECEIPTS[x['name']][1])
                    self.assertIsNone(row['verified'])
                    self.assertIsNone(row['score'])
                    self.assertFalse(row['adopted'] or row['gate_passed'])
                    self.assertEqual(row['executed'], row['forwarded'])
                    self.assertEqual(row['http_confirmed'], row['forwarded'] + row['refused'])
        with self.assertRaisesRegex(ValueError, 'unpaired arms'):
            p.match(arms[0], arms[2])


if __name__ == '__main__':
    unittest.main()
