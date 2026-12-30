"""Build two independent V12 releases without editing an earlier source or target."""
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import tomllib

import intake_build as prior
import lanes_build
from intake_build import APPROVAL, BASE, BATCH, CRATES, build, check, descriptor, encode, file, reader, sha

LANE_SOURCE = '814799d6533e9757c260e6f66fe9190500f9671a'
LANE_RECORD = 'a556883df589a0472b552a0c2ea9d024191d4ab8cb435677732df67f618f154d'
LAYOUT = '593ed2b1009d2ccc1ba02519c80175523cc5c8f3'
NAME = 'ft25-pin'
FILES = ('Cargo.lock', 'Cargo.toml', 'src/lib.rs', 'src/main.rs', 'tests/controller.rs')
PREVIOUS = 'fe06f8ed55eaa07681a7e32c2955b3a0fcabeafd99fdfe41e1493a2ac324c1a2'
KIND = 'pin'
LOCK = '5a3a143d636db52f43a8d1fe5191c4a59ee02a8d355ee98aeadbdc1cc6cf2d90'
CHECKS = (0, 1, 4, 0)


def template(revision):
    check(re.fullmatch('[a-f0-9]{40}', revision) and file(Path(prior.__file__)) == PREVIOUS
          and file(Path(build.__file__)) == prior.BUILDER and file(Path(reader.__file__)) == prior.READER,
          'build procedure')
    subprocess.run(['git', 'merge-base', '--is-ancestor', revision, 'HEAD'], check=True)
    receipt = reader.decode((build.SOURCE/'evidence/ft25_batch_build.json').read_bytes(), APPROVAL)
    data = build.inputs('batch', BATCH)
    reader.inspect(receipt, 'batch', BATCH, data)
    previous = (build.SOURCE/'evidence/ft25_lanes_build.json').read_bytes()
    lanes_build.verify(LANE_SOURCE, previous, LANE_RECORD)
    data = lanes_build.template(LANE_SOURCE)['inputs']
    for item in ('Cargo.toml','Cargo.lock','src/lib.rs','src/main.rs'):
        name = 'ft25/placement/'+item
        path = build.SOURCE/name
        raw = subprocess.check_output(['git', 'show', LAYOUT+':'+BASE+name])
        check(path == path.resolve() and path.read_bytes() == raw, 'placement source')
        data['sources'][name] = descriptor(raw)
    for item in FILES:
        name = 'ft25/'+KIND+'/'+item
        path = build.SOURCE/name
        raw = subprocess.check_output(['git', 'show', revision+':'+BASE+name])
        check(path == path.resolve() and path.read_bytes() == raw, 'pin source')
        data['sources'][name] = descriptor(raw)

    def deps(crate):
        return tomllib.loads((build.HERE/crate/'Cargo.lock').read_text())['package']
    current = deps(KIND)
    local = [x for x in current if x['name'] == NAME]
    expected = dict(name=NAME, version='0.1.0', dependencies=[
        'ft-lab', 'ft25-batch', 'ft25-lanes', 'ft25-placement', 'ft25-runtime', 'libc', 'serde', 'serde_json', 'sha2'])
    layout = [x for x in current if x['name']=='ft25-placement']
    approved = [x for x in deps('placement') if x['name']=='ft25-placement']
    check(layout==approved and len(layout)==1, 'layout')
    check(local == [expected] and file(build.HERE/KIND/'Cargo.lock') == LOCK
          and [x for x in current if x['name'] not in (NAME,'ft25-placement')] == deps('lanes') and
          len(data['sources']) == 43 and len(data['packages']) == 24, 'lock graph')
    data.update(batch_revision=BATCH, batch_receipt=APPROVAL, release_reader=prior.READER,
                toolchain_check=PREVIOUS, lanes_revision=LANE_SOURCE, lanes_receipt=LANE_RECORD,
                placement_revision=LAYOUT, pin_driver=file(Path(__file__).resolve()))
    return dict(version=1, candidate=revision, program=NAME, target=reader.NATIVE, inputs=data,
                virtual_environment=build.ENV, tools=receipt['tools'], test_counts=list(CHECKS))


def coverage(data):
    lines = [s for s in data.splitlines() if s.startswith(b'test result:')]
    check(len(lines) == len(CHECKS), 'target coverage')
    return [reader.test_count(line, count) for line, count in zip(lines, CHECKS, strict=True)]


def roots(root, label):
    check(root.is_absolute() and root.resolve() == root and not root.is_relative_to(Path.cwd())
          and re.fullmatch('[a-z][a-z0-9_]{0,20}', label), 'private storage')
    pair = root/'ft25'/('clean_pin_'+label)
    stage = root/'ft25/pin-target-1/release'/NAME
    check(pair.resolve() == pair and stage.resolve() == stage, 'storage alias')
    return pair, stage


def compile_one(root, work, system, packages, spec):
    build.capacity(root)
    work.mkdir(mode=0o700)
    data = spec['inputs']
    build.pinned.materialize(work, build.SOURCE, root/'cargo', dict(packages=[dict(files=data['sources'])]), packages)
    check(build.pinned.archives(build.SOURCE, work/'cargo')[0] == data['packages'], 'copy')
    args = build.repaired.namespace(data['toolchain']['cc'])
    args.extend(['--ro-bind', system, '/tools', '--ro-bind', work/'source', '/project/'+BASE.rstrip('/'),
                 '--bind', work/'cargo', '/registry', '--bind', work/'build', '/output',
                 '--tmpfs', '/scratch', '--chdir', '/project'])
    for k, v in spec['virtual_environment'].items():
        args.extend(['--setenv', k, v])
    output = work/'build/release'/NAME
    steps, first = [], None
    for cmd in reader.commands(KIND):
        started = time.monotonic()
        with (work/(cmd[0]+'.diagnostic')).open('xb') as stream:
            task = subprocess.run([*args, '/tools/bin/cargo', *cmd], stdin=subprocess.DEVNULL, env={},
                                  stdout=stream, stderr=subprocess.STDOUT, timeout=900)
        check(task.returncode == 0, 'failed '+cmd[0])
        steps.append(dict(command=cmd, exit=0, elapsed_ms=round((time.monotonic()-started)*1000, 3)))
        if first is None:
            first = file(output)
        check(file(output) == first, 'changed release')
    coverage((work/'test.diagnostic').read_bytes())
    raw = output.read_bytes()
    check(raw.startswith(b'\x7fELF') and all(os.fsencode(x) not in raw for x in
          (root, system, work, Path.cwd().resolve(), '/project/research/', '/registry/registry/src/',
           '/output/release/')), 'unnormalized path')
    return dict(steps=steps, sha256=first, bytes=len(raw)), output


def identity(runs):
    check(type(runs) is list and len(runs) == 2, 'independent pair')
    for item in runs:
        check(type(item) is dict and set(item) == {'steps', 'sha256', 'bytes'}
              and reader.digest(item['sha256']) and type(item['bytes']) is int and item['bytes'] > 0
              and type(item['steps']) is list and len(item['steps']) == 4, 'release')
        for step, cmd in zip(item['steps'], reader.commands(KIND), strict=True):
            check(type(step) is dict and set(step) == {'command', 'exit', 'elapsed_ms'}
                  and step['command'] == cmd and type(step['exit']) is int and step['exit'] == 0
                  and type(step['elapsed_ms']) is float and math.isfinite(step['elapsed_ms'])
                  and step['elapsed_ms'] > 0, 'step')
    result = {k: runs[0][k] for k in ('sha256', 'bytes')}
    check(all(runs[1][k] == v for k, v in result.items()), 'build drift')
    return result


def verify(revision, raw, expected, private=None):
    spec = reader.decode(raw, expected)
    key = identity(spec.pop('clean_runs', None))
    check(encode(spec) == encode(template(revision)), 'different profile')
    tests = []
    if private:
        root, label = private
        home, staged = roots(root, label)
        prior.toolchain(root, spec)
        check((home/'verified').read_bytes() == raw and (staged.stat().st_mode & 0o7777) == 0o500,
              'release copy')
        folders, paths = set(), []
        for name in ('a', 'b'):
            stage = home/name
            for part in ('source', 'cargo', 'build'):
                folder = stage/part
                check(folder.resolve() == folder and folder.is_dir(), 'folder')
                folders.add((folder.stat().st_dev, folder.stat().st_ino))
            for source, pin in spec['inputs']['sources'].items():
                src = stage/'source'/source
                check(src.resolve() == src and descriptor(src.read_bytes()) == pin, 'source drift')
            for archive, pin in spec['inputs']['packages'].items():
                check(file(stage/'cargo/registry/cache'/CRATES/archive) == pin, 'package drift')
            tests.append(coverage((stage/'test.diagnostic').read_bytes()))
            paths.append(stage/'build/release'/NAME)
        check(len(folders) == 6, 'repeated root')
        reader.compare([*paths, staged], key)
    return dict(candidate=revision, program=NAME, identity=key, receipt_sha256=expected,
                test_counts=tests, local_bytes_compared=bool(tests), inference_run=False)


def release(root, revision, label):
    pair, staged = roots(root, label)
    check(not pair.exists() and not staged.parent.parent.exists(), 'occupied')
    build.capacity(root)
    spec = template(revision)
    system = prior.toolchain(root, spec)
    cache = root/'cargo'
    deps, paths = build.pinned.archives(build.SOURCE, cache)
    check(cache.resolve() == cache and deps == spec['inputs']['packages'], 'package pins')
    pair.mkdir(mode=0o700)
    results = [compile_one(root, pair/n, system, paths, spec) for n in ('a', 'b')]
    build.equal(results)
    check(encode(spec) == encode(template(revision)) and prior.toolchain(root, spec) == system, 'changed inputs')
    spec['clean_runs'] = [r for r, _ in results]
    identity(spec['clean_runs'])
    raw = encode(spec)
    with (pair/'verified').open('xb') as stream:
        stream.write(raw)
    staged.parent.parent.mkdir(mode=0o700)
    staged.parent.mkdir(mode=0o700)
    with results[0][1].open('rb') as source, staged.open('xb') as target:
        shutil.copyfileobj(source, target)
    staged.chmod(0o500)
    return verify(revision, raw, sha(raw), (root, label))


if __name__ == '__main__':
    os.umask(0o077)
    verb, revision, *args = sys.argv[1:]
    if verb == 'inspect':
        check(not args, 'arguments')
        result = dict(template=sha(encode(template(revision))))
    elif verb == 'verify':
        check(len(args) in (2, 4), 'arguments')
        extra = (Path(args[2]), args[3]) if len(args) == 4 else None
        result = verify(revision, Path(args[0]).read_bytes(), args[1], extra)
    else:
        check(verb == 'build' and len(args) == 2, 'operation')
        result = release(Path(args[0]), revision, args[1])
    print(json.dumps(result, sort_keys=True))
