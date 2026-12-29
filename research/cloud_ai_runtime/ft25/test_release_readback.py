"""Synthetic receipts only. No compiler, diagnostic collection or model execution."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import release_readback as verifier

VERSION = 'b'*40
ORIGIN = {'opaque': 1}


def fixture(kind):
    one = dict(sha256='c'*64, bytes=4, steps=[
        dict(command=cmd, exit=0, elapsed_ms=8.0) for cmd in verifier.commands(kind)])
    return dict(version=1, candidate=VERSION, target=verifier.NATIVE,
                program=verifier.builder.BIN[kind], inputs=deepcopy(ORIGIN),
                virtual_environment=dict(verifier.builder.ENV),
                tools={k: 'd'*64 for k in verifier.TOOLS_USED}, clean_runs=[one, deepcopy(one)])


class Release(unittest.TestCase):
    def test_bytes_and_schema(self):
        for kind in verifier.TESTS:
            doc = fixture(kind)
            raw = verifier.encode(doc)
            parsed = verifier.decode(raw, verifier.sha(raw))
            self.assertEqual(verifier.inspect(parsed, kind, VERSION, ORIGIN),
                             {'sha256': 'c'*64, 'bytes': 4})
            duplicate = raw.replace(b'"version": 1', b'"version": 1, "version": 1')
            for data, pin in [(raw, '1'*64), (raw, None), (duplicate, verifier.sha(duplicate))]:
                with self.assertRaises(ValueError):
                    verifier.decode(data, pin)
            with self.assertRaises(ValueError):
                verifier.inspect(parsed, kind, '9'*40, ORIGIN)
            with self.assertRaises(ValueError):
                verifier.inspect(parsed, kind, VERSION, {'opaque': True})

    def test_commands_and_provenance(self):
        for mutate in (
                lambda d: d.update(version=True),
                lambda d: d.update(extra='new'),
                lambda d: d['tools'].pop('rustfmt'),
                lambda d: d['virtual_environment'].pop('RUSTFLAGS'),
                lambda d: d['clean_runs'].pop(),
                lambda d: d['clean_runs'][1].update(bytes=True),
                lambda d: d['clean_runs'][1].update(bytes=5),
                lambda d: d['clean_runs'][0].update(sha256='2'*64),
                lambda d: d['clean_runs'][0]['steps'].reverse(),
                lambda d: d['clean_runs'][0]['steps'][0]['command'].remove('--locked'),
                lambda d: d['clean_runs'][1]['steps'][-1].update(exit=False),
                lambda d: d['clean_runs'][1]['steps'][2].update(elapsed_ms=float('inf'))):
            doc = fixture('device')
            mutate(doc)
            with self.assertRaises(ValueError):
                verifier.inspect(doc, 'device', VERSION, ORIGIN)
        with self.assertRaises(ValueError):
            verifier.inspect(fixture('batch'), 'device', VERSION, ORIGIN)

    def test_measured_tests(self):
        data = (b'test result: ok. 11 passed; 0 failed; 0 ignored; '
                b'0 measured; 0 filtered out; finished in 0.01s\n')
        self.assertEqual(verifier.test_count(data+data.replace(b'11', b'0'), 11), 11)
        for sample in (data+data, b'', data.replace(b'11', b'10'), data.replace(
                b'0 ignored', b'1 ignored'), data.replace(b'ok.', b'FAILED.')):
            with self.assertRaises(ValueError):
                verifier.test_count(sample, 11)

    def test_independent_identity(self):
        with TemporaryDirectory() as root:
            paths = [Path(root).resolve()/k for k in ('a', 'b', 'approved')]
            for p in paths:
                p.write_bytes(b'unit')
            ident = {'sha256': verifier.sha(b'unit'), 'bytes': 4}
            verifier.compare(paths, ident)
            for candidate in (paths[:2], [paths[0], paths[1], paths[0]]):
                with self.assertRaises(ValueError):
                    verifier.compare(candidate, ident)
            paths[-1].write_bytes(b'edit')
            with self.assertRaises(ValueError):
                verifier.compare(paths, ident)


if __name__ == '__main__':
    unittest.main()
