"""Deterministic counterexamples to incorrect window or visit rollups."""

import unittest

from ledger_paths import duration_within, pair_metrics, requests_within, visits
from ledger_report import planned


class RequestSpans(unittest.TestCase):
    def test_unsorted_nested_and_overlapping(self):
        spans = [(55, 70), (15, 22), (1, 31), (15, 40), (20, 25), (40, 50), (55, 70)]
        self.assertEqual(duration_within(spans, 100), 64)
        self.assertEqual(duration_within([(-0.2, 5), (5, 10)], 10), 10)
        self.assertEqual(duration_within([], 10), 0)

    def test_bad_clock(self):
        for span in ((10, 11), (9, 5), (-3, 2), (1, float('nan'))):
            with self.subTest(span=span), self.assertRaises(AssertionError):
                duration_within([span], 10)

    def test_overlapping_routes_and_unrelated_response(self):
        def request(name, a, b):
            return [name, 1, a, a + 1, b, 10]

        action = dict(
            elapsed=100,
            service=[
                request('profile', 5, 30),
                request('main', 1, 8),
                request('other', 0, 99),
                request('account', 25, 45),
                request('account', 50, 60),
                request('ids', 65, 80),
            ],
        )
        result = requests_within(action)
        self.assertEqual(
            result,
            dict(elapsed=100, covered=69, control=29, account=30, requests=5, bytes=50, outside=31, after=20),
        )


class VisitMatching(unittest.TestCase):
    def setUp(self):
        self.profile = dict(
            walks=[{}],
            timings=[
                dict(kind=kind, name=name, page=page, mode=mode)
                for kind, name, page, mode in planned(501, True)
            ],
        )

    def test_complete_with_two_articles(self):
        groups = visits(self.profile, 501)
        self.assertEqual([len(g) for g in groups], [24, 24, 35, 8])
        self.assertEqual([sum(e['name'] == 'article' for e in g) for g in groups], [0, 0, 0, 2])

    def test_missing_last_page_or_article(self):
        for name in ('relationsPage', 'article', 'close', 'page'):
            with self.subTest(name=name), self.assertRaises(AssertionError):
                data = list(self.profile['timings'])
                remove = max(i for i, e in enumerate(data) if e['name'] == name)
                del data[remove]
                visits(dict(self.profile, timings=data), 501)

    def test_cross_block_slots(self):
        left = {(1, 0): 100, (2, 1): 50, (1, 1): 50, (2, 0): 100}
        right = {(2, 1): 55, (1, 0): 70, (2, 0): 120, (1, 1): 30}
        self.assertEqual(pair_metrics(left, right), (4, 2, -7.5, '-25.0 / 12.5'))
        with self.assertRaises(AssertionError):
            pair_metrics(left, {**right, (3, 0): 0})


if __name__ == '__main__':
    unittest.main()
