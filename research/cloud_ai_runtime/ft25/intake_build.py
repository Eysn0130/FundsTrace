"""Fresh V7 builds using the M69 batch dependency set. No measured target is writable."""
from pathlib import Path
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib

import offline_release as build
import release_readback as reader
from rebuild import BASE, CRATES, TOOLS, check, descriptor, file, sha
from rebuild_v2 import encode

NAME = 'ft25-intake'
BATCH = 'a41629d72f1cb676c07cb4344e80d2dfec427aab'
APPROVAL = 'e2e0dcbd532fb21090eada02ad35a0c4fac48df86321aec28d9a169b67afdbc7'
BUILDER = '7952fb76a61335b0bd5e85be6b69d8b9fd5f96f7dcad004c06836b66bfa75103'
READER = 'f188b8c504efffc2f75b0cb70257e880763a25c97c559c788befab882542f9e1'
EXTRA = ('Cargo.lock', 'Cargo.toml', 'src/main.rs', 'src/lib.rs', 'src/tests.rs')


def inputs(revision):
    check(re.fullmatch('[a-f0-9]{40}', revision) and file(Path(build.__file__)) == BUILDER
          and file(Path(reader.__file__)) == READER, 'build procedure')
    subprocess.run(['git', 'merge-base', '--is-ancestor', revision, 'HEAD'], check=True)
    ref = build.SOURCE/'evidence/ft25_batch_build.json'
    previous = reader.decode(ref.read_bytes(), APPROVAL)
    origin = build.inputs('batch', BATCH)
    reader.inspect(previous, 'batch', BATCH, origin)
    for item in EXTRA:
        name = 'ft25/intake/'+item
        path = build.SOURCE/name
        expected = subprocess.check_output(['git', 'show', revision+':'+BASE+name])
        check(path == path.resolve() and path.read_bytes() == expected, 'unbound V7 source')
        origin['sources'][name] = descriptor(expected)
    def packages(crate):
        return tomllib.loads((build.HERE/crate/'Cargo.lock').read_text())['package']
    packages7, packages6 = packages('intake'), packages('batch')
    extra = [p for p in packages7 if p['name'] == NAME]
    check(len(extra) == 1 and 'source' not in extra[0] and
          [p for p in packages7 if p['name'] != NAME] == packages6
          and len(origin['sources']) == 32 and len(origin['packages']) == 24, 'changed lock graph')
    return dict(origin, batch_revision=BATCH, batch_receipt=APPROVAL, control_reader=READER,
                intake_driver=file(Path(__file__).resolve()))


def template(revision):
    prior = reader.decode((build.SOURCE/'evidence/ft25_batch_build.json').read_bytes(), APPROVAL)
    return dict(version=1, candidate=revision, program=NAME, target=reader.NATIVE, inputs=inputs(revision),
                virtual_environment=build.ENV, tools=prior['tools'])


def private_root(root, label):
    check(root.is_absolute() and root.resolve() == root and not root.is_relative_to(Path.cwd())
          and re.fullmatch('[a-z][a-z0-9_]{0,20}', label), 'root or label')
    attempt = root/'ft25'/('clean_intake_'+label)
    dest = root/'ft25/intake-target-1'
    check(attempt.resolve() == attempt and dest.resolve() == dest, 'storage')
    return attempt, dest


def toolchain(root, spec):
    system = root/'rustup/toolchains'/TOOLS
    check(system.resolve() == system and build.pinned.facts(system) == spec['inputs']['toolchain']
          and spec['tools'] == {name: file(system/'bin'/name) for name in reader.TOOLS_USED},
          'different compiler or tools')
    return system


def compile_one(root, spec, work, archives, system, cache):
    build.capacity(root)
    work.mkdir(mode=0o700)
    origin = spec['inputs']
    build.pinned.materialize(work, build.SOURCE, cache, dict(packages=[dict(files=origin['sources'])]), archives)
    check(build.pinned.archives(build.SOURCE, work/'cargo')[0] == origin['packages'], 'registry copy')
    args = build.repaired.namespace(origin['toolchain']['cc'])
    args += ['--ro-bind', system, '/tools', '--ro-bind', work/'source', '/project/'+BASE.rstrip('/'),
             '--bind', work/'cargo', '/registry', '--bind', work/'build', '/output',
             '--tmpfs', '/scratch', '--chdir', '/project']
    for key, value in spec['virtual_environment'].items():
        args.extend(['--setenv', key, value])
    artifact = work/'build/release'/NAME
    steps, first = [], None
    manifest = ['--manifest-path', BASE+'ft25/intake/Cargo.toml']
    flags = [*manifest, '--release', '--offline', '--locked']
    for cmd in (['build', *flags], ['fmt', *manifest, '--', '--check'], ['test', *flags],
                ['clippy', *flags, '--all-targets', '--', '-D', 'warnings']):
        since = time.monotonic()
        with (work/(cmd[0]+'.diagnostic')).open('xb') as output:
            run = subprocess.run([*args, '/tools/bin/cargo', *cmd], stdin=subprocess.DEVNULL,
                                 stdout=output, stderr=subprocess.STDOUT, env={}, timeout=900)
        check(run.returncode == 0, 'failed '+cmd[0])
        steps.append(dict(command=cmd, exit=run.returncode, elapsed_ms=round((time.monotonic()-since)*1000, 3)))
        if first is None:
            first = file(artifact)
        check(file(artifact) == first, 'binary changed')
    reader.test_count((work/'test.diagnostic').read_bytes(), 7)
    raw = artifact.read_bytes()
    check(raw.startswith(b'\x7fELF') and all(os.fsencode(p) not in raw for p in
          (root, work, system, cache, Path.cwd().resolve(), '/project/research/',
           '/registry/registry/src/', '/output/release/')), 'path remapping')
    return dict(steps=steps, sha256=first, bytes=len(raw)), artifact


def verify_pair(runs):
    check(type(runs) is list and len(runs) == 2, 'pair required')
    for run in runs:
        check(type(run) is dict and set(run) == {'bytes', 'steps', 'sha256'}
              and type(run['bytes']) is int and run['bytes'] > 0 and reader.digest(run['sha256'])
              and type(run['steps']) is list and len(run['steps']) == 4, 'run format')
        for observed, wanted in zip(run['steps'], reader.commands('intake'), strict=True):
            check(type(observed) is dict and set(observed) == {'command', 'exit', 'elapsed_ms'}
                  and type(observed['exit']) is int and observed['exit'] == 0
                  and observed['command'] == wanted and type(observed['elapsed_ms']) is float
                  and math.isfinite(observed['elapsed_ms']) and observed['elapsed_ms'] > 0,
                  'incomplete or different command')
    identity = {k: runs[0][k] for k in ('bytes', 'sha256')}
    check(all(runs[1][k] == val for k, val in identity.items()), 'different V7 builds')
    return identity


def verify(revision, raw, expected, private=None):
    report = reader.decode(raw, expected)
    runs = report.pop('clean_runs', None)
    check(encode(report) == encode(template(revision)), 'build specification changed')
    identity = verify_pair(runs)
    tested = None
    if private:
        root, label = private
        top, dest = private_root(root, label)
        toolchain(root, report)
        check((top/'verified').read_bytes() == raw, 'wrong attempt')
        paths, tested, stamps = [], [], set()
        for leg in ('a', 'b'):
            stage = top/leg
            for sub in ('source', 'cargo', 'build'):
                path = stage/sub
                check(path.resolve() == path and path.is_dir(), 'invalid target')
                stamps.add((path.stat().st_dev, path.stat().st_ino))
            for name, pin in report['inputs']['sources'].items():
                src = stage/'source'/name
                check(src.resolve() == src and descriptor(src.read_bytes()) == pin, 'source drift')
            for name, pin in report['inputs']['packages'].items():
                check(file(stage/'cargo/registry/cache'/CRATES/name) == pin, 'cache drift')
            tested.append(reader.test_count((stage/'test.diagnostic').read_bytes(), 7))
            paths.append(stage/'build/release'/NAME)
        staged = dest/'release'/NAME
        check(len(stamps) == 6 and (staged.stat().st_mode & 0o7777) == 0o500, 'shared or mutable root')
        reader.compare([*paths, staged], identity)
    return dict(candidate=revision, program=NAME, identity=identity, receipt_sha256=expected,
                test_counts=tested, local_bytes_compared=tested is not None, inference_run=False)


def release(root, revision, label):
    top, dest = private_root(root, label)
    check(not dest.exists() and not top.exists(), 'occupied')
    build.capacity(root)
    spec = template(revision)
    system = toolchain(root, spec)
    cache = root/'cargo'
    packages, paths = build.pinned.archives(build.SOURCE, cache)
    check(cache.resolve() == cache and packages == spec['inputs']['packages'], 'registry')
    top.mkdir(mode=0o700)
    pair = [compile_one(root, spec, top/key, paths, system, cache) for key in ('a', 'b')]
    build.equal(pair)
    check(encode(spec) == encode(template(revision)) and toolchain(root, spec) == system,
          'inputs changed')
    spec['clean_runs'] = [record for record, _ in pair]
    identity = verify_pair(spec['clean_runs'])
    raw = encode(spec)
    with (top/'verified').open('xb') as f:
        f.write(raw)
    dest.mkdir(mode=0o700)
    (dest/'release').mkdir(mode=0o700)
    target = dest/'release'/NAME
    with pair[0][1].open('rb') as source, target.open('xb') as out:
        shutil.copyfileobj(source, out)
    target.chmod(0o500)
    check(file(target) == identity['sha256'], 'delivery')
    return verify(revision, raw, sha(raw), (root, label))


if __name__ == '__main__':
    os.umask(0o077)
    verb, revision, *args = sys.argv[1:]
    if verb == 'inspect':
        check(not args, 'arguments')
        spec = template(revision)
        result = dict(sources=len(spec['inputs']['sources']), packages=len(spec['inputs']['packages']),
                      template=sha(encode(spec)))
    elif verb == 'verify':
        check(len(args) in (2, 4), 'arguments')
        extra = (Path(args[2]), args[3]) if len(args) == 4 else None
        result = verify(revision, Path(args[0]).read_bytes(), args[1], extra)
    else:
        check(verb == 'build' and len(args) == 2, 'operation')
        result = release(Path(args[0]), revision, args[1])
    print(json.dumps(result, sort_keys=True))
