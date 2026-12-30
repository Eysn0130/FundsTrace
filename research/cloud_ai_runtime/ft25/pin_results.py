"""Closed-series accounting. Use V9's original vote, source and route readers."""
from pathlib import Path
import sys
from time import process_time_ns

import pin_panel as panel
import pin_plan as plan
from pin_live import header
import lane_controls as controls
import lane_live as live
from lane_results import (MS, ORDER, PRESSURE, actual, changes, dispatches, quality, row)
from lane_panel import METER, select, inventory
from pin_plan import pin, check, encode
from worker import CLOCK, FIRST, decode


def check_process(observation,leg,member):
    info=leg['worker']
    check(observation['slot']==leg['generation']-1 and observation['pid']==info['pid']
          and observation['birth']==info['birth'] and member['worker']==info
          and observation['adapter']==member['adapter'],'mask owner')


class Placements:
    def __init__(self,trace,payload):
        self.policy=payload['policy']
        self.roster=trace['roster']
        self.receipts=iter(trace['arrivals'])
        self.active=self.policy in plan.MASKS
        self.expected=plan.MASKS[self.policy] if self.active else [plan.CPU]*len(self.roster)
        self.stats=[dict(mask=v,checks=dict(birth=0,issue=0,callback=0,delivery=0,host=0),
                         least_threads=None,most_threads=0) for v in self.expected]
        self.cost=[]

    def sample(self,slot,phase,x):
        check(type(slot) is int and 0<=slot<len(self.expected) and
              set(x)=={'mask','adapter_threads','native_threads'} and
              encode(x['mask'])==encode(self.expected[slot]) and type(x['adapter_threads']) is int
              and x['adapter_threads']==1 and type(x['native_threads']) is int
              and x['native_threads']>=1,'effective mask')
        value=self.stats[slot]
        value['checks'][phase]+=1
        n=x['native_threads']
        value['least_threads']=min(value['least_threads'] or n,n)
        value['most_threads']=max(value['most_threads'],n)

    def events(self,wave):
        for e in wave['events']:
            if e.get('event')=='loaded':
                for s,v in enumerate(e['workers']):
                    check(('birth_mask' in v)==self.active,'controller')
                    if self.active:
                        self.sample(s,'birth',v['birth_mask'])
            elif e.get('event')=='sent':
                for v in e['calls']:
                    check(('before' in v)==self.active,'preflight')
                    if self.active:
                        self.sample(v['slot'],'issue',v['before'])

    def read(self,delivery,previous):
        a=next(self.receipts)
        r=delivery['row']
        check(a['id']==r['id'] and previous<=a['before']<a['after']<=delivery['received_ns'],'arrival')
        self.cost.append(a['after']-a['before'])
        for k,v in zip(FIRST,a['group'],strict=True):
            leg=r['legs'][k]
            s=v['slot']
            check_process(v,leg,self.roster[str(s)])
            check(leg['result']['end_ns']<=a['before'] and ('release' in leg)==self.active
                  and ('after' in leg)==self.active,'read order')
            if self.active:
                self.sample(s,'callback',leg['after'])
                self.sample(s,'delivery',leg['release'])
            self.sample(s,'host',v['proof'])

    def finish(self):
        check(next(self.receipts,None) is None and len(self.cost)==24,'receipts')
        return dict(slots=self.stats,total_host_ns=sum(self.cost),worst_host_ns=max(self.cost))


def one(root, family, stamp, packets, labels):
    start = CLOCK()
    cpu = process_time_ns()
    name = stamp['position']
    folder = panel.storage(root, family)/name
    payload = panel.material(family, name, packets)
    meter = decode((folder/'meter').read_bytes())
    trace = decode((folder/'measurement').read_bytes())
    profile = payload['profile']
    control = profile['supervisor'] == 'M22'
    check(trace['version'] == live.VERSION and trace['policy']==payload['policy'] and trace['mode'] == payload['mode']
          and trace['profile'] == profile and trace['complete'] is True and trace['denial'] is None
          and trace['begin_ns'] < trace['closed_ns'] and trace['born'].isdigit(), 'not complete')
    hello = trace['hello']
    if control:
        check(hello is None, 'altered M22')
    else:
        check(hello['binary'] == payload['binary'] and hello['reference'] == live.M22
              and hello['version'] == live.VERSION and hello['profile'] == payload['mode']
              and len(hello['boot']) == 64 and int(hello['boot'],16) > 0, 'boot')
        if payload['policy'] in plan.MASKS:
            check(hello['placement']==header(payload['policy']),'header')
        else:
            check('placement' not in hello,'control')
    audit=Placements(trace,payload)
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
        audit.events(state)
        received = {}
        prior = origin
        for rank, event in enumerate(state['deliveries'], 1):
            audit.read(event,prior)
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
    result = dict(position=name, policy=payload['policy'], supervisor=profile['supervisor'],
        binary=payload['binary'], effective=audit.finish(),
        stamp=pin(stamp), measurement=stamp['measurement'],
        collection_ns=stamp['collection_ns'],
        process=live.seal([trace['parent'], trace['born'], hello, stamp['material']]),
        workers=workers, meter=select(meter, METER), pressure=select(stamp['pressure'], PRESSURE),
        min_reserve_extra_mib=min(reserve) if reserve else None, times=times,
        teardown_ns=trace['closed_ns']-finish, quality=quality(votes,labels))
    result['readback_cpu_ns'] = process_time_ns()-cpu
    result['readback_ns'] = CLOCK()-start
    return result, votes


def publish(root, family, published, revision):
    import pin_verify
    spec, stamps, packets, labels, original = panel.reveal(root, family, published, revision)
    records, compared, all_votes = [], [], {}
    for stamp in stamps:
        arm, decisions = one(root, family, stamp, packets, labels)
        records.append(arm)
        all_votes[arm['position']] = decisions
    for left, right in plan.comparisons():
        compared.append(dict(left=left, right=right, diff=changes(all_votes[left],all_votes[right])))
    report = dict(version=pin_verify.VERSION, checkout=revision, commitment=pin(spec),
                  original=original, inventory=inventory(packets), time_fields=list(ORDER),
                  positions=records, comparisons=compared)
    pin_verify.revision_proof(spec, revision)
    report['summary'] = pin_verify.recompute(report, spec)
    return report


if __name__ == '__main__':
    root, family, source, revision = sys.argv[1:]
    print(encode(publish(Path(root), family, Path(source).resolve(), revision)))
