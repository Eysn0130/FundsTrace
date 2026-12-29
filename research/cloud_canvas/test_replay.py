"""Adversarial checks for the live order control, using synthetic projections."""

from copy import deepcopy
import unittest

from replay_lab import Permutations


class ReplayOrderTest(unittest.TestCase):
    def setUp(self):
        self.rows = {
            "nodes": [{"account": "b"}, {"account": "a"}, {"account": "c"}],
            "edges": [
                {"source": "b", "target": "a", "amount_text": "9999999999999999.99"},
                {"source": "a", "target": "b", "amount_text": "0.03"},
            ],
            "tracked_ids": [20, 1, 41],
        }
        self.replay = Permutations(lambda: deepcopy(self.rows), reverse=False)
        self.replay.arm("add 1", False)
        self.first = self.replay()

    def test_order_varies_per_edit_and_cannot_change_the_inputs(self):
        self.assertEqual(self.rows, self.first)
        for key in self.rows:
            self.rows[key].reverse()
        self.replay.arm("add 2", False)
        other = self.replay()
        self.assertNotEqual(other["nodes"], self.first["nodes"])
        self.replay.arm("add 1", True)
        result = self.replay()
        self.assertEqual(result["nodes"], self.first["nodes"])
        self.assertEqual(result["edges"], self.first["edges"])
        self.assertEqual(result["tracked_ids"], other["tracked_ids"])
        self.replay.arm("add 2", True)
        self.assertEqual(self.replay(), other)
        self.assertEqual(self.rows, other)

    def test_reject_edited_facts_behind_unchanged_identity(self):
        self.rows["edges"][0]["amount_text"] = "9999999999999999.98"
        self.replay.arm("add 1", True)
        with self.assertRaisesRegex(AssertionError, "nonidentical projection"):
            self.replay()

    def test_reject_different_source_membership(self):
        self.rows["tracked_ids"][0] = 9
        self.replay.arm("add 1", True)
        with self.assertRaisesRegex(AssertionError, "nonidentical projection"):
            self.replay()

    def test_reject_duplicate_edge_and_missing_node(self):
        for key in ("edges", "nodes"):
            self.rows = deepcopy(self.first)
            if key == "edges":
                self.rows[key][1] = self.rows[key][0]
            else:
                self.rows[key].pop()
            self.replay.arm("add 1", True)
            with self.assertRaises(AssertionError):
                self.replay()

    def test_reject_ambiguous_or_unknown_pair(self):
        with self.assertRaises(AssertionError):
            self.replay.arm("add 1", False)
        with self.assertRaises(AssertionError):
            self.replay.arm("remove 1", True)
        self.replay.arm("add 1", True)
        with self.assertRaises(AssertionError):
            self.replay.arm("add 1", True)


if __name__ == "__main__":
    unittest.main()
