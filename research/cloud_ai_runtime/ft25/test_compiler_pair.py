"""Path, identity and tamper checks. No invocation of an experimental compiler."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import compiler_pair as pair


class CompilerPair(unittest.TestCase):
    def test_location_changes_inputs_but_flags_remain_equal(self):
        a, b = map(pair.location, pair.ROOTS)
        self.assertNotEqual(a[:2], b[:2])
        for field in ('CARGO_TARGET_DIR', 'TMPDIR', 'CARGO_HOME', 'RUSTUP_HOME', 'PATH'):
            self.assertNotEqual(a[2][field], b[2][field])
        self.assertEqual(a[2]['RUSTFLAGS'], b[2]['RUSTFLAGS'])
        self.assertEqual(len(a[2]['RUSTFLAGS'].split()), 2)
        with self.assertRaises(ValueError):
            pair.location('other')

    def test_readback_binds_inputs_and_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            exe = out / 'build/target/release/ft25-runtime'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'example')
            repo, env = pair.v1.placements('canonical')
            data = dict(mode='canonical', virtual_workdir=repo, build_environment=env)
            row = dict(driver=2, mode='canonical', sha256=pair.v1.sha(b'example'), bytes=7,
                       same_bytes=False, input_sha256=pair.v1.sha(pair.v2.encode(data)),
                       source_path_present=False, registry_path_present=False)
            (out / 'receipt.json').write_bytes(pair.v2.encode(row))
            self.assertEqual(pair.record(out, data), row)
            with self.assertRaisesRegex(ValueError, 'readback'):
                pair.record(out, dict(data, mode='other'))
            exe.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'readback'):
                pair.record(out, data)

    def test_reject_unchecked_components(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ('cargo-1.97.0-' + pair.TARGET + '.tar.xz')).write_bytes(b'')
            with self.assertRaisesRegex(ValueError, 'component'):
                pair.stage_compiler(root, root)
            self.assertFalse((root / 'toolchain').exists())
