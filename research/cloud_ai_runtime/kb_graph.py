"""Fetch only Go module graph metadata for the pinned Linux Lite build.

The offline verification in kb_build stays mandatory. No alternate source,
module substitution, code generation, application operation or model access.
"""
from pathlib import Path
import re
import subprocess
import sys
import time

import kb_build as build
import kb_stage as stage
from worker import check, encode, sha

MOD = '67d61132184430b4f0c1142e10578a5023762080eb239c5948142f4e11d39d4e'
SUM = '05d393ab8b773a993ff35364664d1c52519559eaa5f32a4711e2d94931e8842e'
ARGS = ('mod', 'graph')


def frozen(src):
    check(stage.digest(src/'go.mod') == MOD and stage.digest(src/'go.sum') == SUM,
          'changed module lock')


def scope(root, network):
    work = root/'work'
    mounts = [root/'source', root/'go']
    args = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--symlink', 'usr/bin', '/bin',
            '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']
    if network:
        args.append('--share-net')
        mounts += [Path('/etc')/name for name in ('ssl/certs', 'resolv.conf', 'hosts', 'nsswitch.conf')]
    for path in mounts:
        check(path.resolve() == path and path.exists(), 'untrusted read mount')
        args.extend(['--ro-bind', path, path])
    for sub in (work, work/'tmp', work/'modules', work/'cache'):
        check(sub.resolve() == sub and sub.is_dir(), 'untrusted cache')
    args.extend(['--bind', work, work, '--chdir', root/'source', root/'go/bin/go', *ARGS])
    env = build.environment(root, network)
    check(env['GOVCS'] == '*:off' and env['GOAUTH'] == 'off' and env['GOTOOLCHAIN'] == 'local'
          and env['GOPROXY'] == ('https://proxy.golang.org' if network else 'off')
          and '-mod=readonly' in env['GOFLAGS'].split(), 'dependency policy')
    return args, env


def graph(root, record, network):
    frozen(root/'source')
    args, env = scope(root, network)
    tag = 'metadata' if network else 'offline'
    dst = record/(tag+'.out')
    start = time.monotonic()
    with dst.open('xb') as out, (record/(tag+'.err')).open('xb') as err:
        with subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err) as p:
            try:
                while p.poll() is None:
                    try:
                        p.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        build.capacity(root)
                        check(time.monotonic()-start < 2400 and out.tell() < 32 << 20,
                              'metadata resource bound')
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=20)
        check(p.returncode == 0, 'failed '+tag)
    check(0 < dst.stat().st_size < 32 << 20, 'graph size')
    frozen(root/'source')
    return dst.read_bytes()


def confirm(first, second):
    check(first and first == second, 'network and offline graph differ')
    edges = second.splitlines()
    check(all(len(edge.split()) == 2 for edge in edges), 'missing graph edge')
    return dict(lock=stage.PIN, commit=stage.COMMIT, go_archive=stage.GO_SUM,
                go_mod=MOD, go_sum=SUM, graph_sha256=sha(second), edges=len(edges))


def run(root, label):
    check(re.fullmatch(r'graph[1-9][0-9]{0,3}', label), 'attempt')
    build.capacity(root, initial=True)
    stage.sources(root)
    record = root/('audit-'+label)
    record.mkdir(mode=0o700)
    first = graph(root, record, True)
    second = graph(root, record, False)
    result = confirm(first, second)
    with (record/'checked').open('x') as handle:
        handle.write(encode(result))
    return result


if __name__ == '__main__':
    print(encode(run(stage.folder(sys.argv[1]), sys.argv[2])))
