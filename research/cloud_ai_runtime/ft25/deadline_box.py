"""One private V8 position on a verified paired M22 supervisor. Fresh output only."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from deadline_spec import BASE, ORDER, owner, packet, plan
from deadline_live import SUPERVISOR
from worker import FIRST, check, decode, encode, sha

ROOT = BASE.parents[1]
HERE = BASE/'ft25'
M85 = '316fc84f224d33fc8edf84c03d3f2379a5d0fad9'
M22 = '45d5ddae4a68d3425ce01b1b5a3a8c856db098af'
M83 = '1d0812ecc588d09595a84b17530075fd4d38f09d'
CONTROL = '882b3a7a0e324e728c14305eba923bd52ce1c7091669bc468104599e0048738f'
MOUNT = (BASE/'stage.py', BASE/'worker.py', BASE/'driver.py', BASE/'meter.py', HERE/'deadline_live.py')
PUBLIC = (HERE/'deadline_box.py', HERE/'deadline_spec.py')
MANIFEST = ROOT/'desktop/model-manifest.json'


def material(name, binary, body):
    profile = plan()
    check(name in ORDER and re.fullmatch('[0-9a-f]{64}', binary)
          and sha((encode(profile)+'\n').encode()) == CONTROL and
          sha(body.encode()) == profile['request'] and len(body.encode()) == profile['request_bytes'],
          'unregistered material')
    return dict(mode=name.split('_')[0], cycles=profile['cycles'], packet=body,
                request=profile['request'], controller=binary, owner=owner())


def code(revision, binary):
    check(re.fullmatch('[0-9a-f]{40}', revision), 'checkout')
    defs = {}
    for path in (*MOUNT, *PUBLIC, MANIFEST):
        ref = M83 if path.name == 'deadline_spec.py' else revision if path.parent == HERE else M22
        def raw(commit):
            return subprocess.check_output(['git', 'show', commit+':'+path.relative_to(ROOT).as_posix()])
        data = raw(revision)
        check(path.resolve() == path and data == raw(ref) == path.read_bytes(), 'pin')
        defs[path.name] = sha(data)
    check(len(defs) == 8, 'source set')
    return dict(defs, **{'ft-lab': SUPERVISOR, 'ft25-deadline': binary})


def pressure():
    return {k: int(v) for k, v in map(str.split, Path('/sys/fs/cgroup/memory.events').read_text().splitlines())}


def runnable(root):
    check(Path.cwd() == ROOT and root.is_absolute() and root.resolve() == root
          and not root.is_relative_to(ROOT) and (root/'ft25').resolve() == root/'ft25', 'store')
    cg = Path('/sys/fs/cgroup')
    mem = {k: int(v) for k, v in map(str.split, (cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text()) == 16*1024**3 and mem['anon']+mem['kernel'] < 4*1024**3
          and (cg/'cpu.max').read_text().split() == ['400000', '100000']
          and shutil.disk_usage(root).free > 4*1024**3, 'envelope')


def run(root, name, approved, receipt):
    import deadline_build
    runnable(root)
    release = BASE/'evidence/ft25_deadline_build.json'
    proof = deadline_build.verify(M85, release.read_bytes(), receipt, (root, 'first'))
    check(proof['identity']['sha256'] == approved and proof['local_bytes_compared'], 'release mismatch')
    payload = material(name, approved, packet(root/'dev'))
    primary = root/'target/release/ft-lab'
    secondary = root/'ft25/deadline-target-1/release/ft25-deadline'
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    pins = code(head, approved)

    def verify():
        check(code(head, approved) == pins and sha(primary.read_bytes()) == SUPERVISOR
              and sha(secondary.read_bytes()) == approved and sha(release.read_bytes()) == receipt
              and subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == head, 'unbound')

    verify()
    store = root/'ft25'
    parents = []
    for previous in ORDER[:ORDER.index(name)]:
        path = store/('deadline_'+previous)
        original = (path/'stamp').read_bytes()
        stamp = decode(original)
        check(stamp['name'] == previous and stamp['plan'] == CONTROL and stamp['code'] == pins
              and stamp['checkout'] == head and stamp['release'] == receipt and stamp['parents'] == parents
              and stamp['exit'] == stamp['meter']['survivors'] == stamp['pressure']['oom'] == 0
              and stamp['measurement'] == sha((path/'measurement').read_bytes()), 'missing earlier arm')
        parents.append(sha(original))
    out = store/('deadline_'+name)
    inputs = store/('deadline_'+name+'.material')
    out.mkdir(mode=0o700)
    with inputs.open('x') as sink:
        print(encode(payload), file=sink)
    command = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--new-session',
               '--setenv', 'PATH', '/usr/bin', '--setenv', 'PYTHONPATH', str(BASE),
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']

    def expose(path, dest=None):
        check(path.is_absolute() and path.resolve() == path and path.exists(), 'volume')
        command.extend(['--ro-bind', path, dest or path])

    for item in ('memory.max', 'memory.stat', 'cpu.max'):
        expose(Path('/sys/fs/cgroup')/item)
    for path in (*MOUNT, primary, MANIFEST, root/'b12548', root/'llama.tar.gz'):
        expose(path)
    for role in FIRST:
        expose(root/(role+'.gguf'))
    expose(secondary, '/lab/ft25-deadline')
    expose(inputs, '/lab/material')
    command += ['--bind', out, '/results', '--chdir', ROOT, '/usr/bin/python3', '-B',
                BASE/'meter.py', HERE/'deadline_live.py', root]
    record = dict(name=name, plan=CONTROL, checkout=head, release=receipt, parents=parents,
                  code=pins, material=sha(inputs.read_bytes()))
    before = pressure()
    try:
        with (out/'diagnostic').open('xb') as log:
            proc = subprocess.run(command, env={}, stdout=log, stderr=subprocess.STDOUT, timeout=4000)
        record['exit'] = proc.returncode
        proc.check_returncode()
        verify()
        check(record['material'] == sha(inputs.read_bytes()) and (out/'measurement').is_file(), 'input')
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
