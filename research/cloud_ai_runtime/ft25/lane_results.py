"""V9 post-closure accounting. Never mounted in an inference namespace."""
from collections import Counter
from decimal import Decimal
from pathlib import Path
import sys
from time import process_time_ns

import lane_panel as panel
import lane_controls as controls
import lane_live as live
from lane_plan import check, encode, digest, plan
import readback
import score
import sourcebook
from lane_panel import METER, select
from worker import choice, decode, sha, CLOCK, FIRST

MS = 1_000_000
ORDER = ('received', 'verified', 'rank', 'd1_begin', 'd1_end', 'd3_begin', 'd3_end',
         'd3_generation', 'd1_tokens', 'd3_tokens', 'queue', 'd1_issue', 'd3_issue')
FIELDS = ('tokens', 'digest', 'choice', 'confidence', 'probabilities', 'ok')
CUTS = (score.RAW_CUT, score.CARRIED)
PRESSURE = ('low', 'high', 'max', 'oom', 'oom_kill')


def actual(packet, label, family):
    raw = decode(packet)
    src = raw['state']
    if family == 'development':
        proof = readback.reconcile(src)
        ids, answer = proof['rivals'], proof['exact']
        check({k: Decimal(v)*100 for k, v in label['totals'].items()} == proof['minor'],
              'source sums')
    else:
        proof = sourcebook.prove(decode(src))
        ids, answer = proof['rivals'], proof['answer']
        check(label == dict(request=live.hashed(packet), **proof), 'source evidence')
    check(label['request'] == live.hashed(packet) and answer == label['answer'] and
          set(raw['questions']['choice']['criteria']) == {*ids, 'unknown'}, 'changed rivals')
    return answer


def row(item, job, bound, group, when, which, control, answer, starts):
    raw = item['row']
    got = item['received_ns']
    verified = item['verified_ns']
    j = job['id']
    check(raw['id'] == j and raw['input_digest'] == job['request'] and set(raw['legs']) == set(FIRST)
          and raw['status'] == 'ok' and raw['rust_dispatch'] is True and raw['reuse'] is False and
          when <= got <= verified < when+live.CAP, 'invalid delivery')
    if control:
        hand = job['binding']['scope']
        check(raw['epoch'] == hand['epoch'] and live.binding(hand) == raw['scope_digest']
              and when <= starts[j]['issued_ns'] and starts[j]['budget_ms'] ==
              (when+live.CAP-starts[j]['issued_ns'])//MS, 'authority')
    else:
        check(raw['binding'] == bound and raw['checked_ns'] <= got, 'unbound')
    votes = []
    offsets = []
    submit = []
    for side, role in enumerate(FIRST):
        leg = raw['legs'][role]
        gen = leg['generation']
        w = group[str(gen-1)]
        info = w['worker']
        r = leg['result']
        check(info == leg['worker'] and info['role'] == role and info['pid'] == r['pid']
              and r['request'] == job['request'] and r['bytes'] == len(job['body'].encode())
              and sha(r['raw'].encode()) == r['response'] and when <= r['start_ns'] < r['end_ns'] <= got
              and r['ms'] == (r['end_ns']-r['start_ns'])/MS, 'leg identity')
        if control:
            sent = starts[j]['issued_ns']
            check(sent <= r['start_ns'], 'late submission')
        else:
            sent = starts[gen-1, j]
            check(w['adapter'] == leg['adapter'] and when <= sent == leg['sent_ns'] <= r['start_ns'] and
                  leg['launched_ns'] <= leg['ready_ns'] <= sent and
                  r['end_ns'] <= leg['received_ns'] <= raw['checked_ns'], 'callback')
        a = choice(role, job['body'], r['raw'])
        tokens = decode(r['raw'])['usage']['input_tokens']
        votes.append(dict(**a, ok=a['choice'] == answer, tokens=tokens, digest=r['response']))
        offsets.extend([r['start_ns']-when, r['end_ns']-when])
        submit.append(sent-when)
    # Only the M22 supervisor reports its own queue clock. V9 reports
    # role issue times separately. Both have host-to-native wait.
    queue = round(raw['queue_ms']*MS) if control else None
    clocks = [got-when, verified-when, which, *offsets, raw['legs'][FIRST[1]]['generation'],
              *(a['tokens'] for a in votes), queue, *submit]
    return votes, clocks


def dispatches(state, entries, group, profile, first):
    events = state['events']
    ids = [v['id'] for v in entries]
    check(len(events) >= 2, 'events')
    if profile['supervisor'] == 'M22':
        check([e.get('id') for e in events[:-1]] == ids and all(e['event'] == 'submit' for e in events[:-1]),
              'submission order')
        status = events[-1]
        check(status['ack'] == 'status' and status['active'] is None and len(status['workers']) == 2
              and status['starts'] == 2 and status['held'] is False and status['reserve_mib'] == 0, 'status')
        for i, w in enumerate(sorted(status['workers'], key=lambda v: v['generation'])):
            reg = group[str(i)]
            check(w['generation'] == i+1 and w['adapter'] == reg['adapter']
                  and w['role'] == FIRST[i] and w['pid'] == reg['worker']['pid'], 'status owner')
        return {r['id']: r for r in events[:-1]}, []
    presses = []
    if first:
        initial, loaded = events[:2]
        check(initial['event'] == 'admit' and loaded['event'] == 'loaded'
              and len(group) == len(loaded['workers']), 'startup')
        presses.append(initial['memory'])
        for slot, w in enumerate(loaded['workers']):
            reg = group[str(slot)]
            check(w['worker'] == reg['worker'] and w['adapter'] == reg['adapter']
                  and w['generation'] == slot+1 and state['origin_ns'] <= w['launched_ns'] <= w['ready_ns']
                  and w['ready_ns']-w['launched_ns'] < 120*live.NS, 'startup limit')
        events = events[2:]
    check(events[-1] == dict(event='drained', sequence=state['seq']), 'incomplete')
    calls, queues = {}, [[], []]
    for f in events[:-1]:
        check(f['event'] == 'sent' and f['calls'], 'dispatch')
        presses.append(f['memory'])
        for leg in f['calls']:
            pair = leg['slot'], leg['id']
            check(pair not in calls and 0 <= pair[0] <= profile['copies'], 'replay')
            queues[int(pair[0] > 0)].append(pair[1])
            calls[pair] = leg['sent_ns']
    check(queues == [ids, ids], 'per-role FIFO')
    margins = []
    for mem in presses:
        total, charged, owned = [mem[k] for k in ('total_mib', 'charged_mib', 'owned_anon_mib')]
        available = total-profile['reserve_mib']-charged+owned
        check(total == 16384 and 0 <= owned <= charged <= total-1024 and available >= 0, 'memory')
        margins.append(available)
    return calls, margins


def quality(votes, labels):
    routes = {}
    for threshold in CUTS:
        counts = Counter()
        verified = wrong = wrong_refusal = 0
        for pair, label in zip(votes, labels, strict=True):
            outcome = score.gate(*pair, threshold)
            counts[outcome] += 1
            if outcome == 'proposal':
                if pair[0]['choice'] == label['answer']:
                    verified += 1
                else:
                    wrong += 1
                    wrong_refusal += label['answer'] == 'unknown'
        routes[str(threshold)] = dict(counts=dict(counts), verified_proposals=verified,
                                     incorrect_proposals=wrong, mandatory_errors=wrong_refusal)
    refusal = [v for v,l in zip(votes, labels, strict=True) if l['answer'] == 'unknown']
    return dict(both=sum(a['ok'] and b['ok'] for a, b in votes),
        correct=[sum(v[j]['ok'] for v in votes) for j in range(2)],
        no_unique=len(refusal), both_unknown=sum(x['ok'] and y['ok'] for x,y in refusal),
        reversal_flips=[sum(a[j]['choice'] != b[j]['choice'] for a,b in
                            zip(votes[::2], votes[1::2], strict=True)) for j in range(2)],
        role_response_order=[live.seal([v[j]['digest'] for v in votes]) for j in range(2)],
        thresholds=routes)


def changes(reference, other):
    compared = score.compare(reference, other)
    roles = {}
    for j, name in enumerate(FIRST):
        d = compared[name]
        checks = {k: len(d[k]) for k in FIELDS}
        checks.update({k: d[k] for k in ('max_abs_confidence', 'max_abs_probability')})
        roles[name] = checks
    cuts = {str(v): {k: len(compared[str(v)][k]) for k in ('route_changes', 'crossings')} for v in CUTS}
    correct = lambda x: all(role['ok'] for role in x)
    return dict(roles=roles, thresholds=cuts,
        lost=sum(correct(x) and not correct(y) for x, y in zip(reference, other, strict=True)),
        gained=sum(not correct(x) and correct(y) for x, y in zip(reference, other, strict=True)))


def one(root, family, stamp, packets, labels):
    start = CLOCK()
    cpu = process_time_ns()
    name = stamp['position']
    folder = panel.directory(root, family)/name
    payload = panel.material(family, name, packets)
    meter = decode((folder/'meter').read_bytes())
    trace = decode((folder/'measurement').read_bytes())
    profile = payload['profile']
    control = profile['supervisor'] == 'M22'
    check(trace['version'] == live.VERSION and trace['mode'] == payload['mode']
          and trace['profile'] == profile and trace['complete'] is True and trace['denial'] is None
          and trace['begin_ns'] < trace['closed_ns'] and trace['born'].isdigit(), 'not complete')
    hello = trace['hello']
    if control:
        check(hello is None, 'altered M22')
    else:
        check(hello['binary'] == panel.EXECUTABLE and hello['reference'] == panel.BINARY
              and hello['version'] == live.VERSION and hello['profile'] == payload['mode']
              and len(hello['boot']) == 64 and int(hello['boot'],16) > 0, 'boot')
    group = trace['roster']
    workers = controls.roster(group, profile)
    votes = [None]*24
    times, reserve = [], []
    finish = trace['begin_ns']
    for seq, (slots, state) in enumerate(zip(payload['schedule'], trace['waves'], strict=True), 1):
        origin = state['origin_ns']
        check((origin == finish if seq == 1 else origin >= finish)
              and state['seq'] == seq and state['end_ns'] == origin+live.CAP, 'wave')
        entries = live.offers(packets, slots, seq)
        starts, spare = dispatches(state, entries, group, profile, seq == 1)
        reserve.extend(spare)
        received = {}
        prior = origin
        for rank, event in enumerate(state['deliveries'], 1):
            number = event['row']['id']
            check(number not in received and prior <= event['received_ns'] <= event['verified_ns'], 'order')
            received[number] = rank, event
            prior = event['verified_ns']
        check(sorted(received) == [x['id'] for x in entries] and
              prior <= state['drained_ns'] < origin+live.CAP, 'coverage')
        finish = state['drained_ns']
        for index, job in zip(slots, entries, strict=True):
            rank, event = received[job['id']]
            truth = actual(packets[index], labels[index], family)
            pair, offsets = row(event, job, live.bound(job), group, origin, rank, control, truth, starts)
            check(votes[index] is None, 'duplicate')
            votes[index] = pair
            times.append(offsets)
    check(finish <= trace['closed_ns'] and None not in votes and
          trace['closed_ns']-trace['begin_ns'] <= meter['arm_wall_ms']*MS, 'envelope')
    result = dict(position=name, stamp=panel.pin(stamp), measurement=stamp['measurement'],
        collection_ns=stamp['collection_ns'],
        process=live.seal([trace['parent'], trace['born'], hello, stamp['material']]),
        workers=workers, meter=select(meter, METER), pressure=select(stamp['pressure'], PRESSURE),
        min_reserve_extra_mib=min(reserve) if reserve else None, times=times,
        teardown_ns=trace['closed_ns']-finish, quality=quality(votes,labels))
    result['readback_cpu_ns'] = process_time_ns()-cpu
    result['readback_ns'] = CLOCK()-start
    return result, votes


def publish(root, family, published, revision):
    import lane_verify
    spec, stamps, packets, labels, original = panel.reveal(root, family, published, revision)
    records, compared, all_votes = [], [], {}
    for stamp in stamps:
        arm, decisions = one(root, family, stamp, packets, labels)
        records.append(arm)
        all_votes[arm['position']] = decisions
    for left, right in lane_verify.pairs():
        compared.append(dict(left=left, right=right, diff=changes(all_votes[left],all_votes[right])))
    report = dict(version=lane_verify.VERSION, checkout=revision, commitment=panel.pin(spec),
                  original=original, inventory=panel.inventory(packets), time_fields=list(ORDER),
                  positions=records, comparisons=compared)
    lane_verify.revision_proof(spec, revision)
    report['summary'] = lane_verify.recompute(report, spec)
    return report


if __name__ == '__main__':
    root, family, source, revision = sys.argv[1:]
    print(encode(publish(Path(root), family, Path(source).resolve(), revision)))
