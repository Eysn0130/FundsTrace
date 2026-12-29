"""Offline driver v2. Retain M32's inputs and expose only the missing compiler link."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

import rebuild as v1

DRIVER = 'f3e530ee09799b82ec297747f5d00a05b7487a48bb5c25259c88109dad069e65'
INPUT = 'b1ea3bab4766d65628bc59e0aee9d3bd9068cf0c3a2cad66ed11fac6358e6ff8'
CC = '/usr/bin/x86_64-linux-gnu-gcc-14'
LINK = '/etc/alternatives/cc'


def check_driver():
    v1.check(v1.file(Path(v1.__file__).resolve()) == DRIVER, 'M32 driver digest')


def namespace(cc, *, repaired=True):
    v1.check(Path('/usr/bin/cc').readlink() == Path(LINK)
             and Path('/usr/bin/cc').resolve() == Path(CC)
             and v1.file(Path(CC)) == cc, 'compiler target')
    args = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session',
            '--clearenv', '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/bin', '/bin',
            '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp']
    if repaired:
        args += ['--symlink', CC, LINK]
    return args


def probe(cc):
    for fixed in (False, True):
        args = namespace(cc, repaired=fixed)
        cmd = ['--setenv', 'PATH', '/usr/bin:/bin', '/bin/sh', '-ec',
               'test ! -e /etc/passwd && test ! -e /etc/hosts || exit 2; '
               'if test -x /usr/bin/cc; then cc -dumpfullversion; else echo absent; fi']
        result = subprocess.check_output([*args, *cmd], env={}, timeout=10, text=True)
        v1.check(result.strip() == ('14.2.0' if fixed else 'absent'), 'compiler probe')


def build(opts, info, result, system_root=v1.SYS):
    src, adapter, cache, system = (p.resolve() for p in (
        opts.source, opts.adapter, opts.cargo_home, opts.toolchain))
    out = opts.output
    repo = result['virtual_workdir']
    env = result['build_environment']
    packages, paths = v1.archives(src, cache)
    v1.check(packages == result['packages'], 'changed dependencies')
    v1.check(out.is_absolute() and out.resolve() == out and
             not any(out.is_relative_to(base) for base in
                     (src, adapter, system, cache, Path.cwd())), 'fresh external output')
    v1.check(shutil.disk_usage(out.parent).free > 3 * 2**30, 'disk reserve')
    out.mkdir(mode=0o700)
    v1.materialize(out, src, cache, info, paths)
    args = namespace(result['toolchain']['cc'])
    args += ['--ro-bind', system, system_root, '--ro-bind', out / 'source',
             repo + '/' + v1.BASE.rstrip('/'), '--bind', out / 'cargo', env['CARGO_HOME'],
             '--bind', out / 'build', env['TMPDIR'], '--chdir', repo]
    for key, value in env.items():
        args += ['--setenv', key, value]
    with (out / 'build.log').open('xb') as log:
        cp = subprocess.run([*args, system_root + '/bin/cargo', *v1.ARGS],
                            stdin=subprocess.DEVNULL, stdout=log,
                            stderr=subprocess.STDOUT, env={}, timeout=900)
    v1.check(cp.returncode == 0, 'offline build failed')
    binary = out / 'build/target/release/ft25-runtime'
    digest = v1.file(binary)
    content = binary.read_bytes()
    record = dict(driver=2, mode=result['mode'], sha256=digest, bytes=len(content),
                  same_bytes=digest == v1.EXPECTED, input_sha256=v1.sha(encode(result)),
                  source_path_present=(repo + '/' + v1.BASE + 'src/').encode() in content,
                  registry_path_present=(env['CARGO_HOME'] + '/registry/src/' +
                                         v1.CRATES).encode() in content)
    with (out / 'receipt.json').open('xb') as f:
        f.write(encode(record))
    return record


def encode(item):
    return (json.dumps(item, indent=2, sort_keys=True, allow_nan=False) + '\n').encode()


def inputs(opts):
    check_driver()
    original = argparse.Namespace(**vars(opts))
    original.output = None
    original.mode = 'canonical'
    result = v1.stage(original)
    v1.check(v1.sha(encode(result)) == INPUT, 'M32 inputs')
    return result


def parser():
    p = argparse.ArgumentParser()
    for arg in ('source', 'adapter', 'receipt', 'toolchain', 'cargo-home'):
        p.add_argument('--' + arg, type=Path, required=True)
    p.add_argument('--output', type=Path)
    return p


def main():
    os.umask(0o077)
    p = parser()
    p.add_argument('--mode', default='canonical',
                   choices=('canonical', 'move-source', 'move-registry'))
    opts = p.parse_args()
    result = inputs(opts)
    probe(result['toolchain']['cc'])
    if opts.output:
        info = v1.inventory(opts.receipt, opts.source.resolve(), opts.adapter.resolve())
        result['mode'] = opts.mode
        result['virtual_workdir'], result['build_environment'] = v1.placements(opts.mode)
        print(encode(build(opts, info, result)).decode(), end='')
    else:
        print(encode(dict(driver=2, input_sha256=INPUT, before='absent', after='14.2.0'))
              .decode(), end='')


if __name__ == '__main__':
    main()
