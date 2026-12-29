"""Run the Linux Lite observation with a read-only engine and an empty temporary case."""
from pathlib import Path
import os
import re
import subprocess
import sys

from box_v1 import pressure
from replay_deps import check_trees
from vector_box import P, HERE, ROOT, LAB, ADD
from kb_build import capacity, runtime_identity
from kb_stage import COMMIT, GO_SUM, PIN, TREE, digest, lock
from kb_guard import EMBED, NATIVE, PINNED, SOURCE, check, decode, encode, proof

DRIVER = ('relay_v5.py', 'kb_guard.py', 'lite_trial.py')
UPSTREAM = 'bdb6ea4567e3e54f00f3291c40e76a43e4cfded3'


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, timeout=50).decode().strip()


def bundle(base, build, approval):
    check(re.fullmatch('[a-z0-9]{1,24}', build) and re.fullmatch('[a-f0-9]{64}', approval), 'build')
    path = base/('audit-'+build)/'verified'
    ref = P/'evidence/ft25_lite_build.json'
    check(path == path.resolve() and ref.resolve() == ref and
          git('ls-files', '--error-unmatch', '--', str(ref.relative_to(ROOT))) and path.read_bytes() == ref.read_bytes() and
          digest(ref) == digest(path) == approval and
          not git('status', '--porcelain', '--', str(ref.relative_to(ROOT))), 'unapproved build')
    obj = decode(path.read_bytes())
    src = obj['source']
    linked = path.with_name('linked')
    check(linked.resolve() == linked, 'module location')
    material = decode(linked.read_bytes())
    check(obj['linked'] == len(material['linked']) == len(material['licenses']) > 0 and
          proof(material['linked']) == obj['modules'] and proof(material['licenses']) == obj['licenses'],
          'linked module or license identity')
    check(obj['platform'] == 'linux-amd64' and
          src['lock'] == PIN and src['commit'] == COMMIT and src['source_tree'] == TREE and
          src['go']['sha256'] == GO_SUM and src['license'] == lock()['weknora']['licenseSha256']
          and src['notices'] == lock()['weknora']['noticesSha256'], 'source identity')
    path = base/('runtime-'+build)
    check(obj['runtime'] == runtime_identity(path) and obj['runtime']['binary'] == obj['binary']
          and obj['bytes'] == (path/'fundstrace-kb').stat().st_size, 'runtime identity')
    return path, obj['runtime']


def command(root, task, files, primary, engine):
    args = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--new-session',
            '--setenv', 'PATH', '/usr/bin', '--setenv', 'PYTHONPATH', str(P)+':'+str(ROOT),
            '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'PYTHONDONTWRITEBYTECODE', '1',
            '--setenv', 'FUND_DATA_DIR', '/books', '--ro-bind', '/usr', '/usr',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
            '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/books']

    def bind(path, dest=None):
        check(path.is_absolute() and path.resolve() == path and path.exists(), 'volume')
        args.extend(['--ro-bind', path, dest or path])

    for f in ('memory.max', 'memory.stat', 'cpu.max'):
        bind(Path('/sys/fs/cgroup')/f)
    for f in files:
        bind(f)
    venv = root/'ft25/venv'
    check((venv/'bin/python').resolve().is_relative_to(root/'python'), 'isolated Python')
    for f in (primary, venv, root/'python', ROOT/'app', root/'b12548', root/'llama.tar.gz',
              root/(EMBED+'.gguf'), ROOT/'desktop/model-manifest.json'):
        bind(f)
    bind(engine, '/engine')
    return args+['--bind', task, '/results', '--chdir', ROOT, '/usr/bin/python3', '-B', P/'meter.py',
                 '-c', 'import os,sys; os.execv(sys.argv[1],sys.argv[1:])', venv/'bin/python', '-B',
                 HERE/'lite_trial.py', root]


def run(root, build, approval, name):
    check(root == root.resolve() and root.is_absolute() and not root.is_relative_to(ROOT)
          and re.fullmatch('lite_[a-z0-9_]{1,24}', name), 'location')
    check_trees()
    capacity(root, initial=True)
    check(not git('ls-files', '--others', '-i', '--exclude-standard', '--', 'app') and
          git('rev-parse', 'HEAD:app') == git('rev-parse', UPSTREAM+':app'), 'production drift')
    engine, layout = bundle(root/'kb', build, approval)
    primary = root/'target/release/ft-lab'
    check(digest(primary) == PINNED, 'M22 release')
    files = [P/x for x in LAB]+[HERE/x for x in ADD+DRIVER]
    observed = [*files, P/'kb_build.py', P/'kb_stage.py', Path(__file__)]
    check(not git('status', '--porcelain', '--', *[str(f.relative_to(ROOT)) for f in observed]),
          'uncommitted driver')
    task = root/'ft25'/name
    task.mkdir(mode=0o700)
    args = command(root, task, files, primary, engine)

    def versions():
        return {f.name: digest(f) for f in [*observed, primary]}

    report = dict(profile=NATIVE, name=name, source=SOURCE, approval=approval, runtime=layout,
                  code=versions(), app=git('rev-parse', UPSTREAM+':app'), checkout=git('rev-parse', 'HEAD'))
    before = pressure()
    try:
        with (task/'diagnostic').open('xb') as diag:
            result = subprocess.run(args, stdout=diag, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    env={}, timeout=1800)
        report['exit'] = result.returncode
    except subprocess.TimeoutExpired:
        report['exit'] = 'timeout'
        raise
    finally:
        report['pressure'] = {k: v-before[k] for k, v in pressure().items()}
        if (task/'meter').exists():
            report['meter'] = decode((task/'meter').read_bytes())
        if (task/'events').exists():
            report['events'] = digest(task/'events')
        report['unchanged'] = (report['code'] == versions() and runtime_identity(engine) == layout)
        with (task/'stamp').open('x') as f:
            print(encode(report), file=f)
    check(report['exit'] == report['meter']['exit'] == report['meter']['survivors'] ==
          report['pressure']['oom'] == report['pressure']['oom_kill'] == 0
          and report['unchanged'], 'unsettled engine observation')
    print(name, report['meter']['arm_wall_ms'])


if __name__ == '__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]), *sys.argv[2:])
