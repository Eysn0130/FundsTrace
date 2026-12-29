"""Public source and expected-order freeze only. Does not run any model."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import query_plan as q


class Plan(unittest.TestCase):
    def test_commitment(self):
        d = q.commitment()
        self.assertEqual(d['questions'], '84060794f667328c55b805b6a85730c0bfcad5038d164d59a8ba593daee7bceb')
        self.assertEqual(d['oracle'], '283cd8e6ed8155bdeb4d983b39e41e6e8f63bde764803aefbec9f980bd92b1e1')
        self.assertEqual(d['source_request'], '63d097ab0d4b6b1d3eb479f977ba338630368d6cd115528f86f7a3fd0344e56c')
        self.assertEqual((d['offers'], d['positives'], d['withheld']), (75, 72, 3))

    def test_reverse_position_not_withdrawal(self):
        a, b, c, d = map(q.schedule, q.ORDERS)
        self.assertEqual(a, b)
        self.assertEqual(c, d)
        self.assertEqual(a, list(range(1, 26)))
        self.assertEqual(c, a[:-1][::-1]+[25])
        with self.assertRaises(ValueError):
            q.schedule('packed')

    def test_no_missing_or_ambiguous_lookup(self):
        questions = q.material()
        self.assertEqual(len(set(v for group in questions for v in group)), 75)
        for row in (questions[0][:2], [questions[0][0]]*3, ['unknown']*3, ['cedar basalt']*3):
            with self.assertRaises(ValueError):
                q.truth([row])

    def test_evidence_permutation(self):
        questions = q.material()
        identities = {q.digest(source.encode()) for source in q.DOCS}
        rows = q.truth(questions)
        self.assertEqual(len(rows), 25)
        self.assertTrue(all(set(x) == identities for x in rows))
        self.assertEqual(len(set(tuple(x) for x in rows[:24])), 6)
        self.assertNotEqual(q.seal(rows), q.seal(rows[::-1]))
        self.assertNotEqual(q.seal(rows), q.seal(rows[:24]))


if __name__ == '__main__':
    unittest.main()
