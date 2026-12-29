"""The global member set and currency totals do not determine each directed relationship."""

from copy import deepcopy
import unittest

from source_lab import verify_projection


class SourceProjection(unittest.TestCase):
    def setUp(self):
        self.rows, self.pairs = {}, {}
        self.edges = []
        for i, (a, b, unit, amount) in enumerate(
            [
                ('p', 'q', 'EUR', '9999999999999999.99'),
                ('q', 'p', 'EUR', '9999999999999999.99'),
                ('p', 'r', 'CNY', '0.01'),
            ]
        ):
            ids = [str(9007199254740992 + i * 2 + k) for k in (0, 1)]
            for key in ids:
                self.rows[key] = (None, {'跨账簿事件参考号': str(i), '交易币种': unit, '交易金额': amount})
                self.pairs[key] = (a, b)
            exact = dict(amount=amount, currency=unit)
            self.edges.append([a, b, ids, [exact], [dict(exact, lower=amount, upper=amount)]])
        self.want = set(self.rows)

    def verify(self):
        verify_projection(self.rows, self.pairs, self.want, self.edges)

    def test_wire_permutation_and_removed_pair(self):
        self.edges.reverse()
        self.edges[0][2].reverse()
        self.verify()
        self.want.difference_update(self.edges.pop(1)[2])
        self.verify()

    def test_same_global_totals_wrong_direction(self):
        one, two, _ = self.edges
        one[2], two[2] = two[2], one[2]
        with self.assertRaises(AssertionError):
            self.verify()

    def test_rejects_corrupt_pair(self):
        original = deepcopy(self.edges)
        for path, value in [
            ((0, 0), 'r'),
            ((0, 1), 'r'),
            ((0, 2, 0), self.edges[0][2][1]),
            ((0, 3, 0, 'amount'), '10000000000000000.00'),
            ((0, 3, 0, 'currency'), 'CNY'),
            ((0, 4, 0, 'lower'), None),
            ((2, 4, 0, 'upper'), '0.02'),
            ((1,), self.edges[0]),
        ]:
            with self.subTest(path=path), self.assertRaises(AssertionError):
                self.edges = deepcopy(original)
                parent = self.edges
                for token in path[:-1]:
                    parent = parent[token]
                parent[path[-1]] = value
                self.verify()


if __name__ == '__main__':
    unittest.main()
