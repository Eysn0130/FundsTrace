"""Read a sealed offline build without recompilation or starting the candidate."""
import json
import math
from pathlib import Path
import re
import sys

import offline_release as builder
from rebuild import BASE, CRATES, TOOLS, check, descriptor, file, sha
from rebuild_v2 import encode

TOOLS_USED = ('cargo-fmt', 'rustfmt', 'cargo-clippy', 'clippy-driver')
NATIVE = 'x86_64-unknown-linux-gnu'
TESTS = {'batch': 11, 'device': 11}


def digest(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{64}', value) is not None


def commands(kind):
    manifest = ['--manifest-path', BASE+'ft25/'+kind+'/Cargo.toml']
    flags = [*manifest, '--release', '--offline', '--locked']
    return [['build', *flags], ['fmt', *manifest, '--', '--check'],
            ['test', *flags], ['clippy', *flags, '--all-targets', '--', '-D', 'warnings']]


def inspect(report, kind, revision, origin):
    # Canonical encoding distinguishes bool from int everywhere, including nested inputs.
    check(kind in TESTS and type(report) is dict and set(report) == {'version', 'candidate', 'target', 'program',
          'inputs', 'virtual_environment', 'tools', 'clean_runs'}, 'release format')
    fixed = dict(version=1, candidate=revision, target=NATIVE, program=builder.BIN[kind],
                 inputs=origin, virtual_environment=builder.ENV)
    check(encode({k: report[k] for k in fixed}) == encode(fixed), 'revision, environment or source')
    tools = report['tools']
    check(type(tools) is dict and set(tools) == set(TOOLS_USED)
          and all(digest(v) for v in tools.values()), 'unbound compiler tools')
    pair = report['clean_runs']
    check(type(pair) is list and len(pair) == 2, 'need two builds')
    for build in pair:
        check(type(build) is dict and set(build) == {'steps', 'bytes', 'sha256'} and
              type(build['bytes']) is int and build['bytes'] > 0 and digest(build['sha256']),
              'artifact identity')
        steps = build['steps']
        check(type(steps) is list and len(steps) == 4, 'incomplete build')
        for step, command in zip(steps, commands(kind), strict=True):
            check(type(step) is dict and set(step) == {'command', 'exit', 'elapsed_ms'}
                  and step['command'] == command and type(step['exit']) is int and step['exit'] == 0
                  and type(step['elapsed_ms']) is float and step['elapsed_ms'] > 0
                  and math.isfinite(step['elapsed_ms']), 'failed or changed command')
    identity = {k: pair[0][k] for k in ('sha256', 'bytes')}
    check(all(pair[1][k] == v for k, v in identity.items()), 'different builds')
    return identity


def decode(raw, expected):
    check(digest(expected) and sha(raw) == expected, 'other build receipt')
    record = json.loads(raw)
    check(type(record) is dict and encode(record) == raw, 'noncanonical record')
    return record


def test_count(data, expected):
    # Never include local test output in the public return.
    lines = [s for s in data.splitlines() if s.startswith(b'test result:')]
    counts = []
    for line in lines:
        got = re.fullmatch(rb'test result: ok\. ([0-9]+) passed; 0 failed; 0 ignored; '
                           rb'0 measured; 0 filtered out; finished in [0-9]+(?:\.[0-9]+)?s', line)
        check(got is not None, 'tests not clean')
        counts.append(int(got[1]))
    check(counts and counts[0] == expected and sum(counts) == expected, 'test coverage')
    return sum(counts)


def compare(paths, identity):
    check(len(paths) == 3, 'two roots and one copy required')
    stamps = set()
    for path in paths:
        stat = path.stat()
        check(file(path) == identity['sha256'] and stat.st_size == identity['bytes'],
              'artifact bytes')
        stamps.add((stat.st_dev, stat.st_ino))
    check(len(stamps) == 3, 'copy reused')
    check(paths[0].read_bytes() == paths[1].read_bytes() == paths[2].read_bytes(),
          'changed after hashing')


def local(root, label, kind, report, identity, raw):
    check(re.fullmatch('[a-z][a-z0-9_]{0,20}', label) and root.is_absolute()
          and root.resolve() == root and not root.is_relative_to(Path.cwd()), 'private root')
    system = root/'rustup/toolchains'/TOOLS
    check(system.resolve() == system and builder.pinned.facts(system) == report['inputs']['toolchain']
          and {k: file(system/'bin'/k) for k in TOOLS_USED} == report['tools'], 'different toolchain')
    top = root/'ft25'/('clean_'+kind+'_'+label)
    check((top/'verified').read_bytes() == raw, 'different attempt')
    paths, tests, roots = [], [], set()
    for k in ('a', 'b'):
        stage = top/k
        for d in ('source', 'cargo', 'build'):
            directory = stage/d
            check(directory.resolve() == directory and directory.is_dir(), 'expected fresh directory')
            roots.add((directory.stat().st_dev, directory.stat().st_ino))
        for name, fingerprint in report['inputs']['sources'].items():
            item = stage/'source'/name
            check(item.resolve() == item and descriptor(item.read_bytes()) == fingerprint,
                  'modified source')
        for name, fingerprint in report['inputs']['packages'].items():
            check(file(stage/'cargo/registry/cache'/CRATES/name) == fingerprint, 'modified package')
        tests.append(test_count((stage/'test.diagnostic').read_bytes(), TESTS[kind]))
        paths.append(stage/'build/release'/report['program'])
    check(len(roots) == 6, 'shared build directories')
    approved = root/'ft25'/(kind+'-target-1')/'release'/report['program']
    check(approved.stat().st_mode & 0o7777 == 0o500, 'changed mode')
    compare([*paths, approved], identity)
    return tests


def verify(kind, revision, raw, expected, private=None):
    report = decode(raw, expected)
    identity = inspect(report, kind, revision, builder.inputs(kind, revision))
    tests = None
    if private is not None:
        root, label = private
        tests = local(Path(root), label, kind, report, identity, raw)
    return dict(version=1, candidate=revision, program=report['program'],
                receipt_sha256=expected, identity=identity, test_counts=tests,
                local_bytes_compared=tests is not None, inference_run=False)


if __name__ == '__main__':
    kind, revision, name, expected, *args = sys.argv[1:]
    check(len(args) in (0, 2), 'arguments')
    print(json.dumps(verify(kind, revision, Path(name).read_bytes(), expected, args or None),
                     sort_keys=True))
