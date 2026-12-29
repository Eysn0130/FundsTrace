"""Non-compiling controls for the new clean release comparison."""
import json
from pathlib import Path
import tempfile
import unittest

import offline_release as tool

BATCH = 'a41629d72f1cb676c07cb4344e80d2dfec427aab'
DEVICE = '877183171a14c60c2d9fcbab887d58d3bb682dfa'


class Release(unittest.TestCase):
    def test_lock_coverage(self):
        public = json.loads((tool.SOURCE/'evidence/ft25_build_input.json').read_bytes())
        for name in ('batch', 'device'):
            text = (tool.HERE/name/'Cargo.lock').read_text()
            self.assertEqual(tool.locked(name, text), public['packages'])
            for changed in [text.replace('registry+', 'other+', 1),
                            text.replace('ft-lab', 'other'),
                            text.replace('[[package]]', '[[other]]', 1)]:
                with self.assertRaises((ValueError, KeyError)):
                    tool.locked(name, changed)

    def test_source_set(self):
        for kind, version in [('batch', BATCH), ('device', DEVICE)]:
            # Source discovery at the sealed commit never compiles or touches a target.
            selected = tool.sources(kind, version)
            self.assertEqual('ft25/engine/src/main.rs' in selected, kind == 'batch')
            self.assertIn('laptop.json', selected)
            self.assertNotIn('ft25/lookup_v6.py', selected)
            self.assertTrue(all('..' not in Path(k).parts and not Path(k).is_absolute()
                                for k in selected))

    def test_ambiguous_source(self):
        for name, version in [('unknown', BATCH), ('batch', 'HEAD'), ('../batch', DEVICE)]:
            with self.assertRaises(ValueError):
                tool.sources(name, version)

    def test_no_reused_binary(self):
        with tempfile.TemporaryDirectory() as d:
            x, y = Path(d)/'one', Path(d)/'two'
            x.write_bytes(b'control')
            y.write_bytes(b'control')
            rec = dict(sha256=tool.file(x), bytes=x.stat().st_size)
            tool.equal([(rec, x), (rec, y)])
            for pair in ([(rec,x)], [(rec,x),(rec,x)]):
                with self.assertRaises(ValueError):
                    tool.equal(pair)
            y.write_bytes(b'altered')
            with self.assertRaises(ValueError):
                tool.equal([(rec,x), (rec,y)])


if __name__ == '__main__':
    unittest.main()
