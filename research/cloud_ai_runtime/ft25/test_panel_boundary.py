"""Synthetic boundary tests. No attempt contents are accessible to the reader."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import panel_boundary as p


class Progress(unittest.TestCase):
    def test_no_early_read(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            dest = root/'fresh'
            dest.mkdir()
            spec = p.SPEC.read_bytes()
            for path in (root/'commitment.json', dest/'spec'):
                path.write_bytes(spec)
            arm = dest/'00_control'
            arm.mkdir()
            (arm/'receipts').write_text('inaccessible')
            (dest/'private_seed').write_text('inaccessible')
            original = Path.read_bytes
            def allowed(path):
                self.assertIn(path.name, ('frozen.json', 'commitment.json', 'spec', '00_control.pinned'))
                return original(path)
            with patch.object(Path, 'read_bytes', allowed):
                self.assertEqual(p.observe(root)['unsealed'], 1)
                (dest/'00_control.pinned').write_text('opaque')
                self.assertEqual(p.observe(root)['sealed'], 1)
                self.assertIsNone(p.observe(root)['observed_outcomes'])

    def test_inconsistent_metadata(self):
        raw = p.SPEC.read_bytes()
        for tried, signed, failed in ((['01_serial'], {}, []), ([], {'00_control': 'b'*64}, []),
                                     (['00_control'], {'00_control': ''}, []),
                                     (['00_control'], {'00_control': '0'*64}, ['00_control'])):
            with self.assertRaises(ValueError):
                p.boundary(raw, tried, signed, failed)
        with self.assertRaises(ValueError):
            p.boundary(raw+b' ', [], {}, [])

    def test_incomplete_is_never_a_timeout(self):
        raw = p.SPEC.read_bytes()
        a = p.boundary(raw, ['00_control'], {}, [])
        b = p.boundary(raw, ['00_control'], {}, ['00_control'])
        self.assertEqual(a['unsealed'], b['unsealed'])
        self.assertEqual((a['failed_markers'], b['failed_markers']), (0, 1))
        for observation in (a, b):
            self.assertNotIn('timeout', json.dumps(observation))
            self.assertIsNone(observation['observed_outcomes'])


if __name__ == '__main__':
    unittest.main()
