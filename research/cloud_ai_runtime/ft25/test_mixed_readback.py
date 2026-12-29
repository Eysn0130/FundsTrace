"""The registered M28 reader and the separate missing-import fix."""
from pathlib import Path
import runpy
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import mixed_readback as extra
import summary_v3 as original
from readback_v1 import hex_digest, pin


class MixedObserver(unittest.TestCase):
    def test_pinned_name_resolution_only(self):
        self.assertEqual(pin(extra.SOURCE), extra.M28_READER)
        self.assertNotIn('hex_digest', vars(original))
        self.assertIn('hex_digest', original.run.__code__.co_names)
        scope = runpy.run_path(str(extra.SOURCE), init_globals={'hex_digest': hex_digest})
        self.assertIs(scope['hex_digest'], hex_digest)
        self.assertNotIn('hex_digest', vars(original))
        for name in ('bound_revision', 'check_front', 'offsets', 'reconcile_wave', 'run'):
            self.assertEqual(getattr(original, name).__code__, scope[name].__code__)

    def test_no_additional_inputs_or_capabilities(self):
        for name in ('unregistered', 'topo_packed_ab', 'mix_invalid/observer'):
            with self.assertRaisesRegex(ValueError, 'store'):
                extra.run(Path.cwd(), name)
        self.assertNotIn('hex_digest', vars(original))

    def test_unchanged_hex_validation(self):
        self.assertTrue(extra.hex_digest('a'*64))
        for bad in ('a'*63, 'A'*64, 'z'*64, '', '0'*62+'  '):
            self.assertFalse(extra.hex_digest(bad))
