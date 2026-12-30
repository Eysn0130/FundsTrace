"""V11 build receipt tests. No compiler or model invocation."""
from copy import deepcopy
from pathlib import Path
import unittest

import ground_build as build


def pair():
    steps = [dict(command=cmd, exit=0, elapsed_ms=1.5) for cmd in build.reader.commands('ground')]
    leader = dict(steps=steps, sha256='3'*64, bytes=345)
    return [leader, deepcopy(leader)]


def results(counts):
    return b'\n'.join(('test result: ok. %d passed; 0 failed; 0 ignored; 0 measured; '
                       '0 filtered out; finished in 0.01s' % n).encode() for n in counts)


class Release(unittest.TestCase):
    def test_separate_crate(self):
        meta = build.tomllib.loads((build.build.HERE/'ground/Cargo.toml').read_text())
        self.assertEqual(meta['package']['name'], 'ft25-ground')
        self.assertFalse(meta['package']['publish'])
        self.assertEqual(build.file(build.build.HERE/'ground/Cargo.lock'),
                         '29c508c9ef31e523419d413e1b1202fb0c96fa40260f08e0446971413f739773')
        self.assertEqual(build.file(Path(build.prior.__file__)), build.PREVIOUS)

    def test_all_registered_sources(self):
        p = build.build.HERE/'ground'
        actual = [f.relative_to(p).as_posix() for f in p.rglob('*.rs')]
        self.assertEqual(sorted([*actual, 'Cargo.lock', 'Cargo.toml']), sorted(build.FILES))
        self.assertEqual(sum(f.read_text().count('#[test]') for f in p.rglob('*.rs')), sum(build.CHECKS))
        self.assertEqual(build.CHECKS, (0, 1, 10, 0))
        before = build.tomllib.loads((build.build.HERE/'qcpu/Cargo.lock').read_text())
        after = build.tomllib.loads((p/'Cargo.lock').read_text())
        self.assertEqual([x for x in after['package'] if x['name'] != 'ft25-ground'], before['package'])

    def test_pair(self):
        self.assertEqual(build.identity(pair()), dict(sha256='3'*64, bytes=345))
        for bad in ([], pair()[:1], pair()+pair()):
            with self.assertRaises(ValueError):
                build.identity(bad)
        for malformed in ({'sha256': '4'*64}, {'bytes': True}, {'bytes': 123},
                          {'extra': 1}, {'steps': []}):
            bad = pair()
            bad[1].update(malformed)
            with self.assertRaises(ValueError):
                build.identity(bad)

    def test_complete_steps(self):
        for mod in ({'exit': 1}, {'exit': False}, {'elapsed_ms': 0.0}, {'elapsed_ms': float('nan')},
                    {'command': ['build']}, {'step': True}):
            s = pair()
            s[0]['steps'][0].update(mod)
            with self.assertRaises(ValueError):
                build.identity(s)
        s = pair()
        s[1]['steps'].reverse()
        with self.assertRaises(ValueError):
            build.identity(s)

    def test_all_targets(self):
        self.assertEqual(build.coverage(results((0, 1, 10, 0))), [0, 1, 10, 0])
        for v in ((0, 1, 11, 0), (11, 1), (0, 1, 9, 0), (0, 1, 10, 0, 0), (1, 11, 0)):
            with self.assertRaises(ValueError):
                build.coverage(results(v))
        with self.assertRaises(ValueError):
            build.coverage(results((0, 1, 10, 0)).replace(b'0 ignored', b'1 ignored', 1))


if __name__ == '__main__':
    unittest.main()
