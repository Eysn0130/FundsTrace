"""Operator-only freeze and collection for the separate V9 first-queue comparison."""
from collections import Counter
from pathlib import Path
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
from time import process_time_ns

import lane_plan as plan
from lane_plan import BASE, M22, BINARY, check, digest, encode
sys.path.insert(0, str(BASE))
from worker import CLOCK, FIRST, decode

HERE = BASE/'ft25'
ROOT = BASE.parents[1]
RELEASE = '814799d6533e9757c260e6f66fe9190500f9671a'
APPROVAL = 'a556883df589a0472b552a0c2ea9d024191d4ab8cb435677732df67f618f154d'
EXECUTABLE = '95bf5ac626247a1c7e8fba2adc1110310cbce4c3dc83eb3317bec137176a9c16'
REGISTRATION = 'da9c3c3f8cad6bc072705a32d36a412c27328fbf'
CONTROL = 'b0adb5d5c46d318c0c6835dc4b9a5fa04b8b829f271e141c55f074e55646c7b3'
DEV_INPUT = '042940dab75fff5b51cc81ec976e09363ac3dc274a85d846656c76cc8340bb28'
DEV_ORACLE = 'fd3db742c61a896a6497bd136d55b20b4693b4d5ded6b9b6b5addc690f608abe'
PROGRAM = ('driver.py', 'stage.py', 'meter.py', 'worker.py')
OPERATOR = ('score.py', 'sourcebook.py', 'readback.py', 'truth.py')
ADDED = ('lane_live.py', 'lane_panel.py', 'lane_results.py', 'lane_verify.py',
         'lane_fault.py', 'lane_controls.py')
BUILD = ('lanes_build.py', 'intake_build.py', 'release_readback.py',
         'offline_release.py', 'rebuild.py', 'rebuild_v2.py')
METER = ('arm_wall_ms', 'cpu_s', 'samples', 'sampled_tree_kib', 'sampled_anon_kib',
         'sampled_servers_kib', 'major_faults', 'exit', 'immediate_survivors', 'survivors')
MANIFEST = ROOT/'desktop/model-manifest.json'
LIMITS = ('memory.max', 'memory.stat', 'cpu.max')
SCHEME = 'ft25-first-queue-commitment/1'


def select(record, fields):
    # Same numeric contract as the existing vector readback. No broad
    # transport imports or extra capabilities in the supervisor study.
    out = {k: record[k] for k in fields}
    check(all(type(x) in (float, int) and math.isfinite(x) and 0 <= x < 2**53
              for x in out.values()), 'invalid measurement')
    return out


def head():
    return subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()


def pin(value):
    return digest((encode(value)+'\n').encode())


def write(path, value):
    with path.open('x') as file:
        print(encode(value), file=file)


def original(revision, path):
    check(re.fullmatch(r'[0-9a-f]{40}',revision) and path == path.resolve()
          and path.is_relative_to(ROOT), 'source')
    return subprocess.check_output(['git', 'show', revision+':'+path.relative_to(ROOT).as_posix()])


def code(revision):
    check(re.fullmatch(r'[0-9a-f]{40}', revision) and pin(plan.plan()) == CONTROL, 'registration')
    inputs = {BASE/k: M22 for k in (*PROGRAM, *OPERATOR)}
    inputs.update({MANIFEST: M22, HERE/'lane_plan.py': REGISTRATION,
                   HERE/'deadline_spec.py': '1d0812ecc588d09595a84b17530075fd4d38f09d'})
    inputs.update({HERE/k: revision for k in ADDED})
    inputs.update({HERE/k: RELEASE for k in BUILD})
    assets = {}
    for path, ref in inputs.items():
        data = path.read_bytes()
        check(data == original(ref, path) == original(revision, path), 'unbound source')
        assets[path.name] = digest(data)
    check(len(inputs) == len(assets), 'name conflict')
    return assets


def bins(root):
    return root/'target/release/ft-lab', root/'ft25/lanes-target-1/release/ft25-lanes'


def verify(root, full=False):
    import lanes_build
    public = BASE/'evidence/ft25_lanes_build.json'
    check(digest(public.read_bytes()) == APPROVAL, 'release pin')
    if full:
        proof = lanes_build.verify(RELEASE, public.read_bytes(), APPROVAL, (root, 'first'))
        check(proof['identity']['sha256'] == EXECUTABLE and proof['local_bytes_compared'], 'staged proof')
    for path, expected in zip(bins(root), (BINARY, EXECUTABLE), strict=True):
        check(path.resolve() == path and digest(path.read_bytes()) == expected, 'binary')


def room(root):
    check(Path.cwd() == ROOT and root.is_absolute() and root == root.resolve()
          and not root.is_relative_to(ROOT) and (root/'ft25').resolve() == root/'ft25', 'private storage')
    cg = Path('/sys/fs/cgroup')
    used = {k: int(n) for k, n in map(str.split, (cg/'memory.stat').read_text().splitlines())}
    check(int((cg/'memory.max').read_text()) == 16*1024**3 and
          sum(used[k] for k in ('anon', 'kernel', 'shmem')) < 4*1024**3 and
          (cg/'cpu.max').read_text().split() == ['400000', '100000'] and
          shutil.disk_usage(root).free > 4*1024**3, 'capacity')


def directory(root, family):
    check(family in plan.SETS, 'unknown corpus')
    folder = root/'ft25'/('lanes_'+family)
    check(folder.resolve() == folder, 'alias')
    return folder


def population(root, family, seed):
    """Operator only. Never accessible from either inference program."""
    if family == 'development':
        from score import freeze_check
        from readback import reconcile
        check(seed is None, 'fixed sources')
        packets, labels, previous = freeze_check(root/'dev')
        check(previous['inputs_sha256'] == DEV_INPUT and previous['truth_sha256'] == DEV_ORACLE,
              'different development set')
        counts, totals = Counter(), Counter()
        for i, (packet, label) in enumerate(zip(packets, labels, strict=True)):
            raw = decode(packet)
            result = reconcile(raw['state'])
            check(result['exact'] == label['answer'] and
                  set(raw['questions']['choice']['criteria']) == {*result['rivals'], 'unknown'}, 'rivals')
            if i % 2 == 0:
                counts.update(result['counts'])
                totals.update(result['minor'])
        check(totals == previous['totals_minor_units'] and sum(counts.values()) == previous['records'],
              'source reconciliation')
    else:
        from sourcebook import make, audit
        check(family == 'fresh' and type(seed) is str and seed.isdigit() and 0 <= int(seed) < 2**192,
              'seed shape')
        packets, labels = make(int(seed), blocks=1)
        prior = audit(packets, labels)
        counts, totals = prior['counts'], prior['minor_units']
        check(sum(counts.values()) == prior['original_records'], 'source count')
    check(len(packets) == len(labels) == len(set(packets)) == 24 and
          counts.keys() == totals.keys() and all(type(x) is int for x in totals.values()), 'population')
    summary = dict(scale=2, counts=dict(counts), minor={k: str(v) for k, v in totals.items()},
                   originals=sum(counts.values()), abstention_packets=sum(x['answer']=='unknown' for x in labels))
    return packets, labels, summary


def inventory(packets):
    check(len(packets) == len(set(packets)) == 24, 'packet inventory')
    rows = []
    for i, packet in enumerate(packets):
        body = decode(packet)
        options = body['questions']['choice']['criteria']
        order = list(options.items())
        if not i % 2:
            previous = body['state'], order
        else:
            check(previous == (body['state'], order[::-1]), 'different source or incomplete reversal')
        rows.append(dict(request=digest(packet.encode()), size=len(packet.encode()),
                         source=digest(body['state'].encode()), ordered_choices=pin(order),
                         alternatives=len(order)))
    return rows


def specification(family, revision, assets, packets, labels, summary, seed, prep, cpu):
    return dict(schema=SCHEME, family=family, candidate=RELEASE, executable=EXECUTABLE, receipt=APPROVAL,
                registration=CONTROL, reference=BINARY, launcher=revision, sources=assets,
                packets=pin(packets), oracle=pin(labels), source_audit=pin(summary),
                inventory=pin(inventory(packets)), prep_cpu_ns=cpu,
                commitment=pin([family, seed, packets, labels, summary]), prep_ns=prep,
                positions=plan.plan()['positions'], offers=plan.plan()['offers_per_set'])


def freeze(root, family):
    room(root)
    verify(root, True)
    d = directory(root, family)
    check(not d.exists(), 'occupied')
    revision = head()
    assets = code(revision)
    start = CLOCK()
    cpu = process_time_ns()
    seed = str(secrets.randbits(192)) if family == 'fresh' else None
    packets, labels, summary = population(root, family, seed)
    cpu = process_time_ns()-cpu
    elapsed = CLOCK()-start
    spec = specification(family, revision, assets, packets, labels, summary, seed, elapsed, cpu)
    d.mkdir(mode=0o700)
    write(d/'private', seed)
    write(d/'packets', packets)
    write(d/'spec', spec)
    return spec


def commitment(root, family, published):
    d = directory(root, family)
    raw = published.read_bytes()
    spec = decode(raw)
    check(raw == (d/'spec').read_bytes() and pin(spec) == digest(raw) and
          len(spec) == 18 and spec['family'] == family and spec['schema'] == SCHEME
          and type(spec['prep_cpu_ns']) is int and spec['prep_cpu_ns'] > 0
          and spec['candidate'] == RELEASE and spec['executable'] == EXECUTABLE
          and spec['receipt'] == APPROVAL and spec['registration'] == CONTROL and spec['reference'] == BINARY
          and spec['sources'] == code(spec['launcher']) and spec['positions'] == plan.plan()['positions']
          and spec['offers'] == 336 and type(spec['prep_ns']) is int and spec['prep_ns'] > 0,
          'different commitment')
    for field in ('packets', 'oracle', 'source_audit', 'inventory', 'commitment'):
        check(re.fullmatch('[0-9a-f]{64}', spec[field]), 'digest')
    return spec


def certified(root, family, published):
    spec = commitment(root, family, published)
    check(published == BASE/'evidence'/('ft25_lanes_'+family+'_frozen.json') and
          original(head(), published) == published.read_bytes(), 'unpublished commitment')
    check(subprocess.run(['git', 'merge-base', '--is-ancestor', spec['launcher'], 'HEAD']).returncode == 0,
          'unrelated revision')
    return spec


def pressure():
    return {k: int(v) for k, v in map(str.split, Path('/sys/fs/cgroup/memory.events').read_text().splitlines())}


def isolated(root, program, material, out):
    """Only pinned mounted source and the current input cross this boundary."""
    check(program in ('lane_fault.py', 'lane_live.py') and out == out.resolve() and
          out.is_relative_to(root/'ft25') and out.is_dir(), 'namespace')
    command = ['/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--clearenv', '--new-session',
               '--setenv', 'PATH', '/usr/bin', '--setenv', 'PYTHONPATH', str(BASE),
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
               '--symlink', 'usr/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp']

    def mount(path, target=None):
        check(path.is_absolute() and path.resolve() == path and path.exists(), 'mount')
        command.extend(['--ro-bind', path, target or path])

    for name in LIMITS:
        mount(Path('/sys/fs/cgroup')/name)
    primary, secondary = bins(root)
    for item in (*(BASE/f for f in PROGRAM), HERE/'lane_live.py', primary, MANIFEST, root/'b12548',
                 root/'llama.tar.gz', *(root/(role+'.gguf') for role in FIRST)):
        mount(item)
    if program == 'lane_fault.py':
        mount(HERE/program)
    mount(secondary, '/lab/ft25-lanes')
    mount(material, '/lab/material')
    return command+['--bind', out, '/results', '--chdir', ROOT, '/usr/bin/python3', '-B',
                    BASE/'meter.py', HERE/program, root]


def material(family, position, packets):
    profile = plan.plan()
    check(position in profile['positions'] and family in plan.SETS and len(packets) == 24, 'offering')
    mode = position.split('_')[0]
    return dict(mode=mode, binary=EXECUTABLE, packets=packets, profile=profile['profiles'][mode],
                schedule=profile['schedules'][family])


def capture(root, folder, position, data, revision, spec_hash, parent, *, fault=False):
    start_ns = CLOCK()
    room(root)
    verify(root)
    check(head() == revision, 'checkout changed')
    attempt = folder/position
    input_file = folder/(position+'.material')
    check(not any(p.exists() or p.is_symlink() for p in (attempt, input_file)), 'partial arm')
    attempt.mkdir(mode=0o700)
    write(input_file, data)
    command = isolated(root, 'lane_fault.py' if fault else 'lane_live.py', input_file, attempt)
    stamp = dict(position=position, revision=revision, commitment=spec_hash, material=pin(data), parent=parent)
    start = pressure()
    try:
        with (attempt/'diagnostic').open('xb') as log:
            stamp['exit'] = subprocess.run(command, env={}, stdin=subprocess.DEVNULL, stdout=log,
                                           stderr=subprocess.STDOUT, timeout=1500).returncode
        check(stamp['exit'] == 0 and (attempt/'measurement').is_file(), 'incomplete')
        verify(root)
        check(head() == revision and digest(input_file.read_bytes()) == stamp['material'], 'input changed')
        stamp['finished'] = True
    finally:
        stamp['collection_ns'] = CLOCK()-start_ns
        stamp['pressure'] = {k: v-start[k] for k, v in pressure().items()}
        for name in ('meter', 'measurement', 'refusal'):
            if (attempt/name).is_file():
                stamp[name] = digest((attempt/name).read_bytes())
        write(attempt/'stamp', stamp)


def locked(d, position, revision, spec_hash, parent):
    """Opaque file identity checks only. Never decode a model reply here."""
    folder = d/position
    check(folder == folder.resolve() and folder.is_dir(), 'alias')
    raw = (folder/'stamp').read_bytes()
    stamp = decode(raw)
    meter = decode((folder/'meter').read_bytes())
    check(digest(raw) == pin(stamp) and 'refusal' not in stamp and not (folder/'refusal').exists()
          and stamp['position'] == position and stamp['revision'] == revision
          and stamp['commitment'] == spec_hash and stamp['parent'] == parent and stamp['finished'] is True
          and stamp['exit'] == meter['exit'] == meter['survivors'] == 0
          and stamp['pressure']['oom'] == stamp['pressure']['oom_kill'] == 0
          and type(stamp['collection_ns']) is int and stamp['collection_ns'] >= meter['arm_wall_ms']*10**6 > 0
          and meter['samples'] > 0 and meter['sampled_tree_kib'] > 0
          and stamp['meter'] == digest((folder/'meter').read_bytes())
          and stamp['measurement'] == digest((folder/'measurement').read_bytes())
          and stamp['material'] == digest((d/(position+'.material')).read_bytes()), 'chain')
    return stamp


def chain(root, family, published, revision, *, collect=False):
    room(root)
    d = directory(root, family)
    spec = certified(root, family, published)
    check(original(revision, published) == published.read_bytes(), 'revision')
    verify(root, True)
    signature = parent = pin(spec)
    positions = spec['positions']
    if collect:
        check(head() == revision, 'wrong checkout')
    else:
        check({p.name for p in d.iterdir() if p.is_dir()} == set(positions)
              and all((d/n/'stamp').is_file() for n in positions), 'not sealed')
    packets = decode((d/'packets').read_bytes())
    check(pin(packets) == spec['packets'] and pin(inventory(packets)) == spec['inventory'], 'different inputs')
    stamps = []
    for i, name in enumerate(positions):
        inputs = material(family, name, packets)
        if collect and not (d/name/'stamp').is_file():
            check(all(not (d/v).exists() and not (d/(v+'.material')).exists() for v in positions[i:]),
                  'unsealed position')
            check(code(spec['launcher']) == spec['sources'], 'changed source')
            capture(root, d, name, inputs, revision, signature, parent)
        record = locked(d, name, revision, signature, parent)
        check(record['material'] == pin(inputs), 'unauthorized input')
        parent = pin(record)
        stamps.append(record)
        if collect:
            print(i+1, parent, flush=True)
    check(code(spec['launcher']) == spec['sources'] and len(set(map(pin, stamps))) == 14, 'source drift')
    verify(root, True)
    return spec, stamps


def boundary(root, family, published, revision):
    """Answer-free status only. Never continue a position that was started."""
    d = directory(root, family)
    spec = certified(root, family, published)
    check(original(revision, published) == published.read_bytes(), 'unknown revision')
    return opaque_status(d, spec, revision)


def opaque_status(d, spec, revision):
    from lane_live import DENIALS
    family = spec['family']
    names = spec['positions']
    check(names == plan.plan()['positions'] and family in plan.SETS, 'unregistered')
    found = [k for k in names if (d/k).exists() or (d/(k+'.material')).exists()]
    check(found == names[:len(found)], 'non-contiguous series')
    signature = previous = pin(spec)
    status = dict(registered=14, offers=336, closed=0, last=None, partial=None, scores=None)
    for i, name in enumerate(found):
        position = d/name
        check(position.resolve() == position, 'alias')
        path = position/'stamp'
        if not path.is_file():
            check(i+1 == len(found), 'hole')
            status['partial'] = dict(position=name, stamp=None, reason=None)
            break
        raw = path.read_bytes()
        stamp = decode(raw)
        check(path.resolve() == path and digest(raw) == pin(stamp) and stamp['parent'] == previous
              and stamp['commitment'] == signature and stamp['position'] == name
              and stamp['revision'] == revision, 'history')
        previous = pin(stamp)
        if stamp.get('finished') is not True:
            check(i+1 == len(found), 'continued after failure')
            item = dict(position=name, stamp=previous, reason=None)
            if 'refusal' in stamp:
                file = position/'refusal'
                check(file.resolve() == file and digest(file.read_bytes()) == stamp['refusal'], 'status')
                details = decode(file.read_bytes())
                values = select(details, ('waves_started','scheduled','observed_deliveries','elapsed_ns'))
                check(details['reason'] in (*DENIALS,'host_error') and values['scheduled'] == 24 and
                      values['observed_deliveries'] <= 24 and
                      values['waves_started'] <= len(plan.plan()['schedules'][family]), 'unsafe status')
                item.update(reason=details['reason'], **values)
            status['partial'] = item
            break
        check(stamp['exit'] == 0 and 'refusal' not in stamp, 'invalid close')
        status.update(closed=i+1, last=previous)
    return status


def reveal(root, family, published, revision):
    spec, stamps = chain(root, family, published, revision)
    d = directory(root, family)
    # Only reached after all 14 registered positions are pinned and complete.
    seed = decode((d/'private').read_bytes())
    packets, labels, summary = population(root, family, seed)
    expected = specification(family, spec['launcher'], spec['sources'], packets, labels, summary,
                             seed, spec['prep_ns'], spec['prep_cpu_ns'])
    check(encode(spec) == encode(expected), 'different evidence')
    return spec, stamps, packets, labels, summary


if __name__ == '__main__':
    os.umask(0o077)
    action, store, family, *args = sys.argv[1:]
    root = Path(store)
    if action == 'freeze':
        check(not args, 'argument')
        print(encode(freeze(root, family)))
    elif action == 'check':
        file, = args
        print(pin(commitment(root, family, Path(file).resolve())))
    elif action == 'boundary':
        file, revision = args
        print(encode(boundary(root, family, Path(file).resolve(), revision)))
    else:
        check(action == 'run' and len(args) == 2, 'operation')
        chain(root, family, Path(args[0]).resolve(), args[1], collect=True)
