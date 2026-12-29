"""Controlled compiler and path comparisons, with no network or source modifications."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

import rebuild as v1
import rebuild_v2 as v2

TARGET = 'x86_64-unknown-linux-gnu'
V2 = '9639d5d9f7ff2c67441220f9d212026ad7ef176f2a04c62d5d125cb116cb213a'
LOCK = '123d92510742839f4dadba8c347b9e8e9f7891f01f5a0c2fa56fff0bfa2a2139'
COMPONENTS = {
    'cargo': (11147356, '5c5bc94af02797b699bb7d4e85b356192eab9fb50376053a1e6edf509fcf7129'),
    'rustc': (81045896, '0a8787303c88b018af61b5c53a0c7024d516d175e623eeab35a35eab11dbcad0'),
    'rust-std': (30076456, '0c43618128a7a6b96b0b04c04cf7b28dd52fb0991a74c9615fbd1a684ff88712'),
}
ROOTS = ('isolated-a', 'different-root-b')


def stage_compiler(archives, out):
    """Use only checked core components, without running any distribution installers."""
    inputs = []
    for name, (size, digest) in COMPONENTS.items():
        stem = name + '-1.97.0-' + TARGET
        src = archives / (stem + '.tar.xz')
        v1.check(src.stat().st_size == size and v1.file(src) == digest, 'component ' + name)
        inputs.append((name, stem, src))
    system = out / 'toolchain'
    system.mkdir(mode=0o700)
    for name, stem, src in inputs:
        component = name if name != 'rust-std' else name + '-' + TARGET
        with tarfile.open(src, 'r:xz') as package:
            package.extractall(out / 'unpacked', filter='data')
        root = out / 'unpacked' / stem / component
        for directory in ('bin', 'lib', 'libexec'):
            if (root / directory).is_dir():
                shutil.copytree(root / directory, system / directory, dirs_exist_ok=True,
                                symlinks=True)
    for item in system.rglob('*'):
        v1.check(item.resolve().is_relative_to(system), 'external toolchain link')
    return system


def identify(system, expected):
    result = {}
    for name in ('cargo', 'rustc'):
        exe = system / 'bin' / name
        version = subprocess.check_output([exe, '--version'], env={}, text=True).strip()
        v1.check(version == expected[name], 'unexpected compiler')
        result[name] = dict(version=version, sha256=v1.file(exe))
    result['rust_lld'] = v1.file(system / 'lib/rustlib' / TARGET / 'bin/rust-lld')
    verbose = subprocess.check_output([system / 'bin/rustc', '-Vv'], env={}, text=True)
    v1.check('host: ' + TARGET in verbose, 'unknown target')
    result['rustc_verbose_sha256'] = v1.sha(verbose.encode())
    return result


def location(root):
    v1.check(root in ROOTS, 'unregistered root')
    # Both flags stay byte-identical even when every virtual build root moves.
    base = '/' + root
    flags = ' '.join('--remap-path-prefix=/' + r + '=ft25' for r in ROOTS)
    system = base + '/compiler'
    repo = base + '/source'
    env = dict(PATH=system + '/bin:/usr/bin:/bin', LANG='C.UTF-8', HOME='/tmp',
               CARGO_HOME=base + '/registry', RUSTUP_HOME=base + '/rustup',
               CARGO_TARGET_DIR=base + '/build/target', TMPDIR=base + '/build',
               CARGO_BUILD_JOBS='1', RUSTFLAGS=flags)
    return system, repo, env


def record(out, result):
    """Reopen every binary and recompute the receipt from fixed inputs."""
    path = out / 'build/target/release/ft25-runtime'
    blob = path.read_bytes()
    env = result['build_environment']
    repo = result['virtual_workdir']
    digest = v1.file(path)
    row = dict(driver=2, mode=result['mode'], sha256=digest, bytes=len(blob),
               same_bytes=digest == v1.EXPECTED, input_sha256=v1.sha(v2.encode(result)),
               source_path_present=(repo + '/' + v1.BASE + 'src/').encode() in blob,
               registry_path_present=(env['CARGO_HOME'] + '/registry/src/' +
                                      v1.CRATES).encode() in blob)
    v1.check((out / 'receipt.json').read_bytes() == v2.encode(row), 'rebuild readback')
    if 'RUSTFLAGS' in env:
        row.update(roots_absent=all(('/' + root).encode() not in blob for root in ROOTS),
                   registry_alias=b'ft25/registry/registry/src/' in blob,
                   source_alias=('ft25/source/' + v1.BASE + 'src/').encode() in blob)
    return row


def checked(opts, peer, inputs, system):
    version = identify(system, peer['tools'])
    builds = {}
    for tag, mode in [('a', 'canonical'), ('b', 'canonical'), ('src', 'move-source'),
                      ('reg', 'move-registry')]:
        repo, env = v1.placements(mode)
        data = dict(inputs, mode=mode, virtual_workdir=repo, build_environment=env)
        builds[tag] = record(opts.previous / ('second_' + tag), data)
    v1.check(builds['a'] == builds['b'], 'non-repeatable canonical builds')
    for tag, use_peer, root in [('compiler', True, None),
                                ('local_a', False, ROOTS[0]), ('local_b', False, ROOTS[1]),
                                ('peer_a', True, ROOTS[0]), ('peer_b', True, ROOTS[1])]:
        case = argparse.Namespace(**vars(opts))
        case.output = opts.output / tag
        data = dict(inputs)
        if use_peer:
            case.toolchain = system
            data['toolchain'] = dict(inputs['toolchain'], **version)
        system_root = v1.SYS
        if root:
            system_root, repo, env = location(root)
            data.update(mode='normalized', virtual_workdir=repo, build_environment=env)
        if not opts.readback:
            v2.build(case, peer, data, system_root)
        builds[tag] = record(case.output, data)
    return dict(version=1, target=TARGET, source=v1.M27, lock=LOCK, builder=V2,
                canonical_input=v2.INPUT, reference=v1.EXPECTED,
                peer_inventory=v1.RECEIPT, peer_executable=peer['executable']['sha256'],
                additional_toolchain=version, builds=builds)


def run(opts):
    v1.check(v1.file(Path(v2.__file__).resolve()) == V2, 'v2 mismatch')
    inputs = v2.inputs(opts)
    v2.probe(inputs['toolchain']['cc'])
    source, adapter = opts.source.resolve(), opts.adapter.resolve()
    v1.check(v1.file(source / 'ft25/engine/Cargo.lock') == LOCK, 'engine lock')
    peer = v1.inventory(opts.receipt, source, adapter)
    dest = opts.output
    v1.check(dest and dest.resolve() == dest and not dest.is_relative_to(Path.cwd())
             and not dest.is_relative_to(source) and not dest.is_relative_to(adapter)
             and not dest.is_relative_to(opts.toolchain.resolve())
             and not dest.is_relative_to(opts.cargo_home.resolve()), 'external scratch')
    if opts.readback:
        system = dest / 'toolchain'
    else:
        v1.check(shutil.disk_usage(dest.parent).free > 6 * 2**30, 'disk reserve')
        dest.mkdir(mode=0o700)
        system = stage_compiler(opts.components.resolve(), dest)
    return checked(opts, peer, inputs, system)


if __name__ == '__main__':
    os.umask(0o077)
    parser = v2.parser()
    parser.add_argument('--components', type=Path, required=True)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--readback', action='store_true')
    print(v2.encode(run(parser.parse_args())).decode(), end='')
