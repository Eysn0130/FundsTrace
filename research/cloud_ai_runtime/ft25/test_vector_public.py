"""Standalone negative rechecks of the synthetic embedding observations."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from vector_public import decode, verify

FILE = Path(__file__).resolve().parents[1] / 'evidence/ft25_vectors.json'


class Public(unittest.TestCase):
    def setUp(self):
        self.d = decode(FILE.read_bytes())
        self.a = self.d['arms'][1]
        self.rows = self.a['rows']

    def test_counts_and_budgets(self):
        summary = verify(self.d)
        self.assertEqual([a['mode'] for a in self.d['arms']], ['control', 'cached', 'cached', 'control'])
        self.assertEqual(summary['control']['matrix_hits'], 0)
        self.assertEqual(summary['cached']['matrix_hits'], 32)
        self.assertEqual(summary['control']['native_calls'], 60)
        self.assertEqual(summary['cached']['native_calls'], 28)
        for arm in summary.values():
            self.assertEqual(arm['offered'], 30)
            self.assertEqual(arm['queries'], 90)

    def test_a_hit_needs_the_original_session_and_complete_matrix(self):
        for i in (0, 3, 6, 8, 10, 11, 13):
            self.setUp()
            self.assertFalse(self.rows[i]['legs'][0]['hit'])
            self.rows[i]['legs'][0] = self.rows[1]['legs'][0].copy()
            with self.assertRaises(ValueError):
                verify(self.d)

    def test_reject_changed_bytes_and_remapped_workers(self):
        for index, field, value in [
            (1, 'from_index', 2), (1, 'worker', 1), (1, 'dispatch', {}),
            (1, 'vector_sha256', 'b'*64), (7, 'request', 'a'*64),
            (0, 'source', 'c'*64), (0, 'worker', 999), (0, 'response', None),
            (0, 'elapsed_ms', 240001), (0, 'input_counts', [1, 1, 1]),
        ]:
            self.setUp()
            self.rows[index]['legs'][0][field] = value
            with self.assertRaises(ValueError):
                verify(self.d)

    def test_changed_citation_rivals_pressure_or_summary(self):
        for change in range(6):
            self.setUp()
            if change == 0:
                self.rows[4]['ranks'][0].reverse()
            elif change == 1:
                self.rows[3]['citations'][2] = self.rows[3]['citations'][1]
            elif change == 2:
                self.d['summary']['cached']['correct'] -= 1
            elif change == 3:
                self.a['pressure']['oom'] = 1
            elif change == 4:
                self.a['workers'][0]['params'] = 'f'*64
            else:
                self.rows[2]['correct'] = False
            with self.assertRaises(ValueError):
                verify(self.d)
