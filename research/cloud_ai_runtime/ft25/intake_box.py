"""Launch only the published V7 material in a fresh offline namespace."""
from pathlib import Path
import os
import subprocess
import sys

from intake_spec import BASE, ORDERS, commitment, owner, request, schedule
from lookup_v6 import SUPERVISOR
from worker import EMBED, check, decode, encode, sha

ROOT = BASE.parents[1]
HERE = BASE/'ft25'
CONTROL = 'b7a8e1142ef0b7d2397ccd95b2b3dd02a9f034f111dcd7aa3cba0f6dbc8ddea6'
MOUNT = (BASE/'stage.py', BASE/'worker.py', BASE/'driver.py', BASE/'meter.py',
         HERE/'lookup_v6.py', HERE/'intake_live.py')


def material(name, binary):
    check(name in ORDERS and len(binary) == 64 and all(k in '0123456789abcdef' for k in binary)
          and sha((encode(commitment())+'\n').encode()) == CONTROL, 'unpublished inputs')
    mode, order = name.split('_')
    return dict(mode=mode, rows=schedule(order), request=request(), binary=binary,
                owners=[owner(i) for i in range(1, 14)])


def hashes(primary, secondary):
    return {p.name: sha(p.read_bytes()) for p in (*MOUNT, HERE/'intake_box.py',
                                                HERE/'intake_spec.py', BASE/'workloads.py',
                                                primary, secondary)}


def pressure():
    return {k: int(v) for k, v in map(str.split, Path('/sys/fs/cgroup/memory.events').read_text().splitlines())}


def run(root, name, approved):
    payload = material(name, approved)
    check(Path.cwd() == ROOT and root.is_absolute() and root.resolve() == root
          and not root.is_relative_to(ROOT), 'private store')
    cg = Path('/sys/fs/cgroup')
    mem = {k: int(v) for k, v in map(str.split, (cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text()) >= 16*1024**3 and mem['anon']+mem['kernel'] < 4*1024**3
          and (cg/'cpu.max').read_text().split() == ['400000', '100000'], 'resource envelope')
    primary = root/'target/release/ft-lab'
    secondary = root/'ft25/intake-target-1/release/ft25-intake'
    code = hashes(primary, secondary)
    check(code['ft-lab'] == SUPERVISOR and code['ft25-intake'] == approved, 'different build')
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    store = root/'ft25'
    for previous in ORDERS[:ORDERS.index(name)]:
        path = store/('intake_'+previous)
        stamp = decode((path/'stamp').read_bytes())
        check(stamp['name'] == previous and stamp['code'] == code and stamp['checkout'] == head
              and stamp['exit'] == stamp['meter']['survivors'] == stamp['pressure']['oom'] == 0
              and stamp['measurement'] == sha((path/'measurement').read_bytes()), 'unclosed predecessor')
    out = store/('intake_'+name)
    inputs = store/('intake_'+name+'.material')
    out.mkdir(mode=0o700)
    with inputs.open('x') as stream:
        print(encode(payload), file=stream)
    command = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--new-session',
               '--setenv', 'PATH', '/usr/bin', '--setenv', 'PYTHONPATH', str(BASE),
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']

    def mount(path, dest=None):
        check(path.is_absolute() and path.resolve() == path and path.exists(), 'volume')
        command.extend(['--ro-bind', path, dest or path])

    for part in ('memory.max', 'memory.stat', 'cpu.max'):
        mount(cg/part)
    for p in MOUNT:
        mount(p)
    mount(primary)
    mount(secondary, '/lab/ft25-intake')
    mount(inputs, '/lab/material')
    mount(root/'b12548')
    mount(root/'llama.tar.gz')
    mount(root/(EMBED+'.gguf'))
    mount(ROOT/'desktop/model-manifest.json')
    command += ['--bind', out, '/results', '--chdir', ROOT, '/usr/bin/python3', '-B',
                BASE/'meter.py', HERE/'intake_live.py', root]
    record = dict(name=name, plan=CONTROL, checkout=head, code=code, material=sha(inputs.read_bytes()))
    before = pressure()
    try:
        with (out/'diagnostic').open('xb') as diagnostic:
            job = subprocess.run(command, stdout=diagnostic, stderr=subprocess.STDOUT, env={}, timeout=900)
        record['exit'] = job.returncode
        job.check_returncode()
        check(hashes(primary, secondary) == code and record['material'] == sha(inputs.read_bytes())
              and (out/'measurement').is_file(), 'changed release')
    finally:
        record['pressure'] = {k: v-before[k] for k, v in pressure().items()}
        if (out/'meter').is_file():
            record['meter'] = decode((out/'meter').read_bytes())
        if (out/'measurement').is_file():
            record['measurement'] = sha((out/'measurement').read_bytes())
        with (out/'stamp').open('x') as sink:
            print(encode(record), file=sink)
    check(record['meter']['exit'] == record['meter']['survivors']
          == record['pressure']['oom'] == record['pressure']['oom_kill'] == 0, 'cleanup')
    print(name, record['meter']['arm_wall_ms'])


if __name__ == '__main__':
    os.umask(0o077)
    run(Path(sys.argv[1]), *sys.argv[2:])
