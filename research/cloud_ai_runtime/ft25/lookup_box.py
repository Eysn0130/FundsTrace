"""Linux FT25 controlled lookup experiment. Never mount the generator or its oracle."""
import json
import os
from pathlib import Path
import subprocess
import sys

from box_v1 import HERE, ROOT, pressure
from query_plan import DOCS, ORDERS, P, commitment, material, schedule
from lookup_v6 import SUPERVISOR
from worker import EMBED, check, decode, encode, sha

CONTROL = '7ba05c15292732f910d0243c7d5e110868178b4407765f28b74d6f338ba53c39'
SOURCES = ('stage.py', 'driver.py', 'meter.py', 'worker.py')


def inputs(name, binary):
    check(name in ORDERS and len(binary) == 64 and all(x in '0123456789abcdef' for x in binary)
          and sha((json.dumps(commitment(), indent=2, allow_nan=False)+'\n').encode()) == CONTROL,
          'new commitment required')
    return dict(mode=name.split('_')[0], binary=binary, documents=DOCS, groups=material(),
                order=schedule(name))


def code(primary, secondary):
    files = [P/x for x in SOURCES]+[HERE/x for x in ('lookup_v6.py', 'query_plan.py', 'lookup_box.py')]
    return {p.name: sha(p.read_bytes()) for p in [*files, primary, secondary]}


def run(root, name, approved):
    payload = inputs(name, approved)
    check(root.is_absolute() and root == root.resolve() and not root.is_relative_to(ROOT), 'store')
    cg = Path('/sys/fs/cgroup')
    values = {k: int(v) for k, v in map(str.split, (cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text()) >= 16*1024**3 and
          values['anon']+values['kernel'] < 4*1024**3, 'memory')
    primary = root/'target/release/ft-lab'
    secondary = root/'ft25/batch-target-1/release/ft25-batch'
    hashes = code(primary, secondary)
    check(hashes[primary.name] == SUPERVISOR and hashes[secondary.name] == approved, 'different build')
    store = root/'ft25'
    for earlier in ORDERS[:ORDERS.index(name)]:
        saved = store/('lookup_'+earlier)
        stamp = decode((saved/'stamp').read_bytes())
        check(stamp['name'] == earlier and stamp['code'] == hashes and
              stamp['exit'] == stamp['meter']['survivors'] == stamp['pressure']['oom'] == 0 and
              stamp['measurement'] == sha((saved/'measurement').read_bytes()), 'predecessor')
    folder = store/('lookup_'+name)
    manifest = store/('lookup_'+name+'.material')
    folder.mkdir(mode=0o700)
    with manifest.open('x') as handle:
        print(encode(payload), file=handle)
    args = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--new-session',
            '--setenv', 'PATH', '/usr/bin', '--setenv', 'PYTHONPATH', str(P),
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']

    def mount(path, target=None):
        check(path.is_absolute() and path.resolve() == path and path.exists(), 'volume')
        args.extend(['--ro-bind', path, target or path])

    for f in ('memory.max', 'memory.stat', 'cpu.max'):
        mount(cg/f)
    for f in SOURCES:
        mount(P/f)
    mount(HERE/'lookup_v6.py')
    mount(primary)
    mount(secondary, '/lab/ft25-batch')
    mount(manifest, '/lab/material')
    mount(root/'b12548')
    mount(root/'llama.tar.gz')
    mount(root/(EMBED+'.gguf'))
    mount(ROOT/'desktop/model-manifest.json')
    args += ['--bind', folder, '/results', '--chdir', ROOT, '/usr/bin/python3', '-B',
             P/'meter.py', HERE/'lookup_v6.py', root]
    report = dict(name=name, code=hashes, plan=CONTROL, material=sha(manifest.read_bytes()),
                  checkout=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip())
    before = pressure()
    try:
        with (folder/'diagnostic').open('xb') as fp:
            run = subprocess.run(args, stdout=fp, stderr=subprocess.STDOUT, env={}, timeout=600)
        report['exit'] = run.returncode
        run.check_returncode()
        check((folder/'measurement').is_file() and code(primary, secondary) == hashes
              and report['material'] == sha(manifest.read_bytes()), 'changed')
    finally:
        report['pressure'] = {k: v-before[k] for k, v in pressure().items()}
        if (folder/'meter').exists():
            report['meter'] = decode((folder/'meter').read_bytes())
        if (folder/'measurement').exists():
            report['measurement'] = sha((folder/'measurement').read_bytes())
        with (folder/'stamp').open('x') as fp:
            print(encode(report), file=fp)
    check(report['meter']['survivors'] == report['pressure']['oom'] == 0, 'cleanup')
    print(name, report['meter']['arm_wall_ms'])


if __name__ == '__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]), *sys.argv[2:])
