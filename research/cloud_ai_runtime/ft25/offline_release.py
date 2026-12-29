"""Offline, normalized, two-root release check for the two unmeasured standalone crates.

The measured M22, M27 and M43 targets are never opened for writing. Each
attempt gets two new private roots. A failed attempt cannot be overwritten.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import tomllib

import rebuild as pinned
import rebuild_v2 as repaired
from rebuild import BASE, TOOLS, check, descriptor, file, sha

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
REPAIRED = '9639d5d9f7ff2c67441220f9d212026ad7ef176f2a04c62d5d125cb116cb213a'
M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
M27 = '1ca23a13bce20336ff3c7f56d62d7bd08aabb55b'
LAB = ('attestation', 'bin/laptop-policy', 'laptop', 'lib', 'main', 'matrix',
       'placement', 'scheduler', 'wire')
LIBRARY = ('authority', 'lib', 'main', 'positions', 'review', 'vectors')
FILES = {'batch': ('lib', 'main', 'process', 'response', 'tests'),
         'device': ('controls', 'lib', 'main', 'protocol', 'reservation', 'tests')}
BIN = {'batch': 'ft25-batch', 'device': 'ft25-device-simulation'}
ENV = dict(CARGO_BUILD_JOBS='1', CARGO_NET_OFFLINE='true', CARGO_HOME='/registry',
           CARGO_TARGET_DIR='/output', HOME='/scratch', TMPDIR='/scratch', LANG='C.UTF-8',
           PATH='/tools/bin:/usr/bin:/bin', RUSTC='/tools/bin/rustc',
           RUSTFLAGS=' '.join('--remap-path-prefix=/'+k+'='+k for k in
                              ('project', 'registry', 'output', 'tools')))


def sources(kind, revision):
    check(kind in BIN and re.fullmatch('[a-f0-9]{40}', revision), 'wrong revision or crate')
    subprocess.run(['git', 'merge-base', '--is-ancestor', revision, 'HEAD'], check=True)
    def group(prefix, names):
        return [prefix+k for k in ('Cargo.toml', 'Cargo.lock')]+[prefix+'src/'+k+'.rs' for k in names]
    pins = {k: M22 for k in group('', LAB)+['laptop.json']}
    if kind == 'batch':
        pins.update({k: M27 for k in group('ft25/engine/', LIBRARY)})
    pins.update({k: revision for k in group('ft25/'+kind+'/', FILES[kind])})
    info = {}
    for name, ref in pins.items():
        raw = (SOURCE/name).read_bytes()
        expected = subprocess.check_output(['git', 'show', ref+':'+BASE+name])
        check((SOURCE/name).resolve() == SOURCE/name and expected == raw, 'source mismatch')
        info[name] = descriptor(raw)
    return info


def locked(kind, data):
    packages = tomllib.loads(data)['package']
    local = {'ft-lab', BIN[kind]}
    if kind == 'batch':
        local.add('ft25-runtime')
    check({p['name'] for p in packages if 'source' not in p} == local and
          len(packages) == len(local)+24, 'dependency count')
    check(all(p['source'] == 'registry+https://github.com/rust-lang/crates.io-index'
              for p in packages if 'source' in p), 'other registry')
    return {p['name']+'-'+p['version']+'.crate': p['checksum'] for p in packages if 'source' in p}


def inputs(kind, revision):
    repaired.check_driver()
    check(file(Path(repaired.__file__)) == REPAIRED, 'different compiler driver')
    base = SOURCE/'evidence/ft25_build_input.json'
    check(file(base) == repaired.INPUT, 'different verified toolchain record')
    earlier = json.loads(base.read_bytes())
    dependencies = locked(kind, (HERE/kind/'Cargo.lock').read_text())
    check(dependencies == earlier['packages'], 'registry bytes changed')
    return dict(sources=sources(kind, revision), packages=dependencies, toolchain=earlier['toolchain'],
                offline_driver=file(Path(__file__).resolve()), parent_input=repaired.INPUT,
                compiler_driver=REPAIRED, original_driver=repaired.DRIVER)


def capacity(root):
    cg = Path('/sys/fs/cgroup')
    usage = {k: int(v) for k, v in map(str.split, (cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text()) >= 16*2**30 and
          usage['anon']+usage['kernel'] < 4*2**30 and shutil.disk_usage(root).free > 5*2**30,
          'capacity')


def compile_one(root, kind, origin, stage, dependencies, system, cache):
    capacity(root)
    stage.mkdir(mode=0o700)
    info = dict(packages=[dict(files=origin['sources'])])
    pinned.materialize(stage, SOURCE, cache, info, dependencies)
    check(pinned.archives(SOURCE, stage/'cargo')[0] == origin['packages'], 'copied dependencies')
    args = repaired.namespace(origin['toolchain']['cc'])
    args += ['--ro-bind', system, '/tools', '--ro-bind', stage/'source', '/project/'+BASE.rstrip('/'),
             '--bind', stage/'cargo', '/registry', '--bind', stage/'build', '/output',
             '--tmpfs', '/scratch', '--chdir', '/project']
    for k, v in ENV.items():
        args += ['--setenv', k, v]
    manifest = ['--manifest-path', BASE+'ft25/'+kind+'/Cargo.toml']
    options = [*manifest, '--release', '--offline', '--locked']
    commands = [('build', options), ('fmt', manifest+['--', '--check']), ('test', options),
                ('clippy', options+['--all-targets', '--', '-D', 'warnings'])]
    binary = stage/'build/release'/BIN[kind]
    first = None
    steps = []
    for op, flags in commands:
        before = time.monotonic()
        with (stage/(op+'.diagnostic')).open('xb') as log:
            cp = subprocess.run([*args, '/tools/bin/cargo', op, *flags], env={}, timeout=900,
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        check(cp.returncode == 0, 'failed '+op)
        steps.append(dict(command=[op, *flags], exit=cp.returncode,
                          elapsed_ms=round(1000*(time.monotonic()-before), 3)))
        if first is None:
            first = file(binary)
        check(file(binary) == first, 'release changed during checks')
    contents = binary.read_bytes()
    for path in (root, Path.cwd().resolve(), system, cache, stage):
        check(os.fsencode(path) not in contents, 'host location embedded')
    check(contents.startswith(b'\x7fELF') and all(s not in contents for s in
          (b'/project/research/', b'/registry/registry/src/', b'/output/release/')), 'remap')
    return dict(steps=steps, sha256=first, bytes=len(contents)), binary


def equal(stages):
    check(len(stages) == 2, 'two builds required')
    first, second = stages
    identities = [k for k in ('sha256', 'bytes')]
    check(first[1] != second[1] and not first[1].samefile(second[1]) and
          all(first[0][k] == second[0][k] for k in identities)
          and all(file(p) == r['sha256'] and p.stat().st_size == r['bytes'] for r, p in stages)
          and first[1].read_bytes() == second[1].read_bytes(), 'independent build mismatch')


def build(root, kind, revision, label):
    check(re.fullmatch('[a-z][a-z0-9_]{0,20}', label) and root.is_absolute() and
          root.resolve() == root and not root.is_relative_to(Path.cwd()), 'private destination')
    capacity(root)
    origin = inputs(kind, revision)
    system, cache = root/'rustup/toolchains'/TOOLS, root/'cargo'
    check(system.resolve() == system and cache.resolve() == cache and
          pinned.facts(system) == origin['toolchain'], 'toolchain')
    deps, paths = pinned.archives(SOURCE, cache)
    check(deps == origin['packages'], 'registry mismatch')
    compiler_tools = {k: file(system/'bin'/k) for k in
                      ('cargo-fmt', 'rustfmt', 'cargo-clippy', 'clippy-driver')}
    output = root/'ft25'/('clean_'+kind+'_'+label)
    target = root/'ft25'/(kind+'-target-1')
    check(output.resolve() == output and target.resolve() == target and not target.exists(), 'occupied')
    output.mkdir(mode=0o700)
    stages = [compile_one(root, kind, origin, output/k, paths, system, cache) for k in ('a', 'b')]
    equal(stages)
    check(origin == inputs(kind, revision) and pinned.facts(system) == origin['toolchain']
          and all(file(system/'bin'/k) == v for k, v in compiler_tools.items()), 'inputs changed')
    report = dict(version=1, candidate=revision, target='x86_64-unknown-linux-gnu',
                  program=BIN[kind], inputs=origin, virtual_environment=ENV,
                  tools=compiler_tools, clean_runs=[v for v, _ in stages])
    with (output/'verified').open('xb') as f:
        f.write(repaired.encode(report))
    target.mkdir(mode=0o700)
    (target/'release').mkdir(mode=0o700)
    approved = target/'release'/BIN[kind]
    with stages[0][1].open('rb') as src, approved.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    check(file(approved) == stages[0][0]['sha256'], 'staging drift')
    approved.chmod(0o500)
    return dict(receipt=file(output/'verified'), program=BIN[kind],
                sha256=file(approved), bytes=approved.stat().st_size)


if __name__ == '__main__':
    os.umask(0o077)
    cmd, kind, revision, *extra = sys.argv[1:]
    if cmd == 'inspect':
        check(not extra, 'arguments')
        data = inputs(kind, revision)
        print(len(data['sources']), len(data['packages']), sha(repaired.encode(data)))
    else:
        check(cmd == 'build' and len(extra) == 2, 'operation')
        print(json.dumps(build(Path(extra[0]), kind, revision, extra[1]), sort_keys=True))
