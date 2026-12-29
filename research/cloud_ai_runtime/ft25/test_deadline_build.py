"""V8 build receipt tests. No compiler or model invocation."""
from copy import deepcopy
from pathlib import Path
import unittest

import deadline_build as build


def pair():
    steps = [dict(command=cmd, exit=0, elapsed_ms=1.5) for cmd in build.reader.commands('deadline')]
    leader = dict(steps=steps, sha256='3'*64, bytes=345)
    return [leader, deepcopy(leader)]


def results(counts):
    return b'\n'.join(('test result: ok. %d passed; 0 failed; 0 ignored; 0 measured; '
                       '0 filtered out; finished in 0.01s' % n).encode() for n in counts)


class Release(unittest.TestCase):
    def test_separate_crate(self):
        meta = build.tomllib.loads((build.build.HERE/'deadline/Cargo.toml').read_text())
        self.assertEqual(meta['package']['name'], 'ft25-deadline')
        self.assertFalse(meta['package']['publish'])
        self.assertEqual(build.file(build.build.HERE/'deadline/Cargo.lock'),
                         '5328a819f03c6933759c9ba5acd1c315246e5cf17370a1725ceaf4b521317265')
        self.assertEqual(build.file(Path(build.prior.__file__)), build.PREVIOUS)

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
        self.assertEqual(build.coverage(results((11, 1, 0))), [11, 1, 0])
        for v in ((12, 0, 0), (11, 1), (10, 1, 0), (11, 1, 0, 0), (1, 11, 0)):
            with self.assertRaises(ValueError):
                build.coverage(results(v))
        with self.assertRaises(ValueError):
            build.coverage(results((11, 1, 0)).replace(b'0 ignored', b'1 ignored', 1))


if __name__ == '__main__':
    unittest.main()
