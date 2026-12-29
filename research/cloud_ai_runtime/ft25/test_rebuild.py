"""Offline checks for the source-only M27 reproduction runner."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from rebuild import descriptor,inventory,placements,shard


class BuildRecord(unittest.TestCase):
    def test_empty_git_blob(self):
        self.assertEqual(descriptor(b'')['blob'],'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391')

    def test_one_path_perturbation(self):
        work,env=placements('canonical')
        other,one=placements('move-source')
        root,two=placements('move-registry')
        self.assertEqual(work,root)
        self.assertNotEqual(work,other)
        self.assertEqual(env,one)
        self.assertEqual([k for k in env if env[k]!=two[k]],['CARGO_HOME'])
        self.assertEqual(env['CARGO_BUILD_JOBS'],'1')
        self.assertNotIn('RUSTFLAGS',env)

    def test_registry_paths(self):
        self.assertEqual([shard(n) for n in ('a','ab','abc','abcd','version_check')],
                         ['1','2','3/a','ab/cd','ve/rs'])
        with self.assertRaises(ValueError):
            shard('../source')

    def test_modified_inventory_rejected_before_source_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            receipt=root/'inventory'
            receipt.write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError,'unreviewed'):
                inventory(receipt,root,root)
