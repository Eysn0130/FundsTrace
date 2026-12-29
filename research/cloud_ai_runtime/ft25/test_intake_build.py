"""Independent V7 closure, byte identity and command checks without executing the candidate."""
from copy import deepcopy
import unittest

import intake_build as v7

REVISION = 'd1da9c4c51f65902b0e00567db9ec4c484190e49'


def example():
    sample = dict(bytes=37, sha256='c'*64, steps=[
        dict(command=cmd, exit=0, elapsed_ms=1.0) for cmd in v7.reader.commands('intake')
    ])
    return [sample, deepcopy(sample)]


class Build(unittest.TestCase):
    def test_parent_graph(self):
        v = v7.template(REVISION)
        deps = v['inputs']
        self.assertEqual(len(deps['sources']), 32)
        self.assertEqual(len(deps['packages']), 24)
        self.assertEqual(deps['sources']['ft25/intake/Cargo.lock']['sha256'],
                         'ea84ca4368713806cc86c598608dd4e249465e2bc86dbca52e9ef70a606e2a01')
        self.assertIn('ft25/batch/src/process.rs', deps['sources'])
        self.assertEqual(v['program'], 'ft25-intake')
        self.assertEqual(v['virtual_environment']['CARGO_NET_OFFLINE'], 'true')
        self.assertEqual(set(v7.build.BIN), {'batch', 'device'})

    def test_wrong_revision(self):
        for ref in ('main', '0'*39, 'abc', '1'*41):
            with self.assertRaises(ValueError):
                v7.inputs(ref)

    def test_both_identical(self):
        pair = example()
        self.assertEqual(v7.verify_pair(pair), dict(bytes=37, sha256='c'*64))
        for value in (pair[:1], pair+pair):
            with self.assertRaises(ValueError):
                v7.verify_pair(value)
        for key, value in (('bytes', True), ('sha256', 'd'*64), ('bytes', 38), ('log', 'x')):
            bad = deepcopy(pair)
            bad[1][key] = value
            with self.assertRaises(ValueError):
                v7.verify_pair(bad)

    def test_exact_recipe(self):
        for i in range(4):
            for k, v in (('exit', False), ('exit', 1), ('elapsed_ms', float('nan')),
                         ('elapsed_ms', -1.0), ('command', ['build'])):
                pair = example()
                pair[1]['steps'][i][k] = v
                with self.assertRaises(ValueError):
                    v7.verify_pair(pair)

    def test_failed_coverage(self):
        for n in (0, 6, 8):
            with self.assertRaises(ValueError):
                v7.reader.test_count(('test result: ok. %d passed; 0 failed; 0 ignored; '
                                      '0 measured; 0 filtered out; finished in 0.01s'%n).encode(), 7)


if __name__ == '__main__':
    unittest.main()
