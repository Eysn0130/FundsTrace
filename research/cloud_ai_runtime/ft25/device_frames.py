"""Additional framing controls for the frozen Linux simulation. No hardware APIs."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from device_replay import BASE, NO_DISPATCH, check, require, scenario, wire

EXE = '04ec4a92d5529fa6ad6d9726fe1bd70f353d609d8680e695053d4e2a47e6891d'
BUILD = '4049295bbd7643bcfaa1b30779d7769a9841e2d527abe7fe69ad49540dca2d21'
LIMIT = 256 * 1024


def same_file(path, pin):
    check(path == path.resolve() and path.is_file() and sha256(path.read_bytes()).hexdigest() == pin,
          'unrecognized simulation artifact')


def controls():
    s = scenario()
    base = wire(s)
    yield 'ordinary', base, None
    yield 'limit', base.ljust(LIMIT), None
    yield 'boundary_plus_one', base.ljust(LIMIT+1), 'size'
    yield 'byte_late', base[:-1].ljust(LIMIT)+base[-1:], 'size'
    yield 'interrupted', base[:-1], 'invalid_trace'
    yield 'second_record', base+b'\n'+base, 'invalid_trace'
    yield 'empty', b'', 'size'
    yield 'no_events', wire(dict(s, events=[])), 'unsupported'
    yield 'unknown_protocol', wire(dict(s, version=2)), 'unsupported'
    yield 'missing_marker', wire({k: v for k, v in s.items() if k != 'simulation_only'}), 'invalid_trace'
    yield 'disabled_marker', wire(dict(s, simulation_only=False)), 'unsupported'
    yield 'wrong_type', wire(dict(s, version=True)), 'invalid_trace'
    yield 'duplicate_id', base.replace(b'"grant":14', b'"grant":15,"grant":14', 1), 'invalid_trace'
    yield 'duplicate_flag', b'{"simulation_only":false,'+base[1:], 'invalid_trace'
    yield 'foreign_field', wire(dict(s, dispatch_allowed=True)), 'invalid_trace'
    value = deepcopy(s)
    value['initial']['view']['shared_as_vram'] = 8192
    yield 'unknown_memory', wire(value), 'invalid_trace'
    value = deepcopy(s)
    value['events'][0]['claim']['charged']['local'] = 0.25
    yield 'fractional_byte', wire(value), 'invalid_trace'
    value = deepcopy(s)
    value['initial']['view']['ram_mib'] = 1 << 64
    yield 'overflow', wire(value), 'invalid_trace'
    first, reply, reap = deepcopy(s['events'])
    events = [first]
    for i in range(61):
        more = deepcopy(first)
        more['stage'] = 'in_flight'
        more['claim']['measured']['at_ms'] = 21+i
        events.append(more)
    reply['claim']['measured']['at_ms'] = 82
    reap['at_ms'] = 83
    events += [reply, reap]
    check(len(events) == 64 and len(wire(dict(s, events=events))) < LIMIT, 'invalid control length')
    yield 'event_limit', wire(dict(s, events=events)), None
    yield 'events_plus_one', wire(dict(s, events=events+[reap])), 'unsupported'


def run(root):
    exe = root/'ft25/device-target-1/release/ft25-device-simulation'
    same_file(BASE/'evidence/ft25_device_build.json', BUILD)
    records = []
    for name, body, denied in controls():
        same_file(exe, EXE)
        p = subprocess.run([exe], input=body, env={}, capture_output=True, timeout=15)
        check(not p.stderr and p.returncode == (2 if denied else 0), name)
        v = json.loads(p.stdout)
        if denied:
            gold = dict(**NO_DISPATCH, simulation_complete=False, denied=denied)
            check(wire(v) == wire(gold), name)
        else:
            require(v, dict(**NO_DISPATCH, simulation_complete=True, state='complete',
                            cleanup_observed=True, first_denial=None, attempts=1))
        records.append([name, len(body), denied, sha256(p.stdout).hexdigest()])
    same_file(exe, EXE)
    check(len({r[0] for r in records}) == len(records) == 20, 'incomplete')
    return dict(**NO_DISPATCH, cases=len(records), refused=sum(bool(t[2]) for t in records),
                observation=sha256(wire(records)).hexdigest())


if __name__ == '__main__':
    print(wire(run(Path(sys.argv[1]))).decode())
