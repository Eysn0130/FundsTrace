"""Isolated V9 process controls. Only a verified child in this private PID namespace can be signalled."""
import os
from pathlib import Path
import signal
import socket
import sys
import time

from lane_live import (CAP, CLOCK, FIRST, NS, Pipe, candidate, check, decode, encode, live,
                       offers, sha, stat, until, verify_delivery)

ORDERS = ('lost_host', 'withdraw', 'cancel', 'worker_exit', 'expiry', 'old_grant', 'reopen')
TRIGGERS = ('lost_host', 'withdraw', 'cancel', 'worker_exit', 'expiry')


def mode(name):
    return 'three' if name == 'old_grant' else 'ahead'


def batch(packet, seq):
    # These three independent synthetic bindings intentionally use identical bytes.
    return offers([packet]*5, [0, 2, 4], seq)


def established(worker):
    """Observe a live HTTP connection at this owned server. No payload inspection."""
    d = Path('/proc', str(worker['pid']))
    args = (d/'cmdline').read_bytes().split(b'\0')
    port = int(args[6])
    descriptors = set()
    for f in (d/'fd').iterdir():
        try:
            descriptors.add(os.readlink(f))
        except FileNotFoundError:
            continue
    for line in (d/'net/tcp').read_text().splitlines()[1:]:
        cells = line.split()
        if (cells[1] == f'0100007F:{port:04X}' and cells[2].startswith('0100007F:')
                and cells[3] == '01' and 'socket:['+cells[9]+']' in descriptors):
            return True
    return False


def intervene(root, parent, desc, threads, action):
    check(action in ('cancel', 'worker_exit', 'expiry') and
          socket.if_nameindex() == [(1, 'lo')] and Path('/proc/1/comm').read_text().strip() == 'bwrap',
          'outside isolation')
    worker = desc['worker']
    pid = worker['pid']
    key = live(root, parent, worker, FIRST[1], threads)
    check(key['adapter'] == desc['adapter'] and worker['role'] == FIRST[1], 'wrong target')
    fd = os.pidfd_open(pid)
    try:
        check(live(root, parent, worker, FIRST[1], threads) == key, 'lost owner')
        check(established(worker), 'not in flight')
        at = CLOCK()
        signal.pidfd_send_signal(fd, signal.SIGKILL if action == 'worker_exit' else signal.SIGSTOP)
        return at
    finally:
        os.close(fd)


def loaded(c, root, trace):
    ready = c.read()
    group = c.read()
    first = c.read()
    check(ready['event'] == 'admit' and group['event'] == 'loaded' and first['event'] == 'sent'
          and len(group['workers']) == 2 and [(x['slot'], x['id']) for x in first['calls']] == [(0, 1), (1, 1)],
          'missing dispatch')
    trace.update(first=first, admission=ready, workers=group['workers'])
    for i, w in enumerate(group['workers']):
        actor = live(root, c.proc.pid, w['worker'], FIRST[i], (1, 3)[i])
        check(actor['adapter'] == w['adapter'] and w['generation'] == i+1, 'process ownership')
        trace['roster'][str(i)] = actor
    check(len({x['worker']['pid'] for x in group['workers']}) == 2, 'same process')
    end = CLOCK()+5*NS
    while not established(group['workers'][1]['worker']):
        check(CLOCK() < end, 'no native connection')
        time.sleep(.005)
    trace['connected_ns'] = CLOCK()


def interrupt(c, root, trace, entries, action):
    c.start(entries, 1, trace['origin_ns'])
    loaded(c, root, trace)
    if action in ('cancel', 'expiry', 'worker_exit'):
        trace['intervention_ns'] = intervene(root, c.proc.pid, trace['workers'][1], 3, action)
    if action == 'cancel':
        # D3 is stopped. Seeing D1's second dispatch proves its first callback
        # has been accepted without authorizing a partial pair.
        event = c.read()
        check(event['event'] == 'sent' and [(v['slot'], v['id']) for v in event['calls']] == [(0, 2)],
              'missing first leg')
        trace['after_first'] = event
    trace['trigger_ns'] = trace['intervention_ns'] if action in ('worker_exit', 'expiry') else CLOCK()
    if action == 'lost_host':
        c.proc.stdin.close()
    elif action == 'withdraw':
        c.send('withdraw', binding=entries[0]['binding'])
    elif action == 'cancel':
        c.send('cancel', id=1)


def rebinding(c, root, trace, entries, packet):
    origin = trace['origin_ns']
    state = dict(seq=1, origin_ns=origin, end_ns=origin+CAP, events=[], deliveries=[])
    trace['prior'] = state
    pending = {v['id']: v for v in entries}
    with until(origin+CAP):
        for row in candidate(c, entries, state):
            at = CLOCK()
            item = pending.pop(row['id'])
            verify_delivery(trace, root, item, row, origin, at)
            state['deliveries'].append(dict(row=row, received_ns=at, verified_ns=CLOCK()))
    check(not pending and len(trace['roster']) == 4, 'prior wave')
    items = batch(packet, 2)
    # Fresh IDs and sequence cannot revive an earlier issuance.
    for current, retired in zip(items, entries, strict=True):
        current['binding'] = retired['binding']
    trace['trigger_ns'] = CLOCK()
    c.start(items, 2, trace['trigger_ns'])


def control(root, data):
    name = data['action']
    check(name in ORDERS, 'operation')
    origin = CLOCK()
    trace = dict(action=name, origin_ns=origin, profile=data['profile'], roster={}, trailing=[])
    entries = batch(data['packet'], 1)
    with Pipe(root, mode(name), data['binary']) as c:
        check(sha(Path('/proc', str(c.proc.pid), 'exe').read_bytes()) == data['binary'], 'supervisor')
        hello = c.hello()
        trace.update(hello=hello, parent=c.proc.pid, born=stat(c.proc.pid)[2])
        if name in TRIGGERS:
            interrupt(c, root, trace, entries, name)
        elif name == 'old_grant':
            rebinding(c, root, trace, entries, data['packet'])
        else:
            check(data['previous'] != c.boot, 'repeated challenge')
            trace.update(previous=data['previous'], trigger_ns=CLOCK())
            c.send('start', wave=dict(boot=data['previous'], sequence=1, origin_ns=origin,
                                      end_ns=origin+CAP, offers=entries))
        while True:
            frame = c.read()
            trace['seen_ns'] = CLOCK()
            if frame.get('event') == 'closed':
                trace['reason'] = frame.get('reason')
                break
            trace['trailing'].append(frame)
        check(not c.proc.stdout.read(1), 'post-close delivery')
        trace['exit'] = c.proc.wait(10)
    trace['end_ns'] = CLOCK()
    check(all(not Path('/proc', str(w['worker']['pid'])).exists() and
              not Path('/proc', str(w['adapter'])).exists() for w in trace['roster'].values()), 'survivor')
    with Path('/results/measurement').open('x') as out:
        print(encode(trace), file=out)
    check(trace['exit'] == 2 and trace['reason'] and all(
          name == 'expiry' and x.get('event') == 'sent' for x in trace['trailing']), 'late delivery')


if __name__ == '__main__':
    control(Path(sys.argv[1]), decode(Path('/lab/material').read_bytes()))
