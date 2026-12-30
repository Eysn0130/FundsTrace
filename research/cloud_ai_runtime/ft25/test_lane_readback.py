"""Artificial traces in temporary directories. Zero runtime or model credit."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import lane_panel as p
import lane_controls as c
import lane_live as h
import lane_results as r
import lane_verify as v
from lane_plan import encode, plan

MS = h.MS


def synthetic_workers(conf):
    roster = {}
    descriptors = []
    for k in range(conf['copies']+1):
        role = h.FIRST[int(k > 0)]
        item = dict(c.profile(role, conf['d3' if k else 'd1']), pid=10+2*k, birth=str(k+5),
                    verify_ms=1, load_ms=2, peak_kib=50000)
        roster[str(k)] = dict(worker=item, issued=str(k+4), adapter=9+2*k)
        descriptors.append(dict(generation=k+1, adapter=9+2*k, worker=item,
                                launched_ns=5*MS, ready_ns=8*MS))
    return roster, descriptors


def reply(packet, leg, start, duration):
    worker = leg['worker']
    parsed = h.decode(packet)
    keys = parsed['questions']['choice']['criteria']
    answer = dict(type='choice', choice='unknown', confidence=1,
                  probabilities={k:int(k=='unknown') for k in keys})
    raw = encode(dict(model=worker['role'], usage=dict(input_tokens=50, output_tokens=0),
                      answers=dict(choice=answer)))
    return dict(pid=worker['pid'], request=h.hashed(packet), response=h.hashed(raw),
                bytes=len(packet.encode()), raw=raw, start_ns=start, end_ns=start+duration*MS, ms=duration)


def artificial(packets, name, visit):
    fixture = p.material('fresh', name, packets)
    mode, conf = fixture['mode'], fixture['profile']
    ctrl = conf['supervisor'] == 'M22'
    group, workers = synthetic_workers(conf)
    hello = None if ctrl else dict(event='ready', boot=p.pin(visit), binary=p.EXECUTABLE,
                                   version=h.VERSION, reference=h.M22, profile=mode)
    memory = dict(total_mib=16384, charged_mib=350, owned_anon_mib=100)
    waves = []
    for seq, slots in enumerate(fixture['schedule'], 1):
        time = (1+1000*(seq-1))*MS
        events, received = [], []
        if not ctrl and seq == 1:
            events += [dict(event='admit', memory=memory), dict(event='loaded', workers=workers)]
        for i, job in enumerate(h.offers(packets, slots, seq)):
            key = job['id']
            at = time+(i*100+500)*MS
            issued = time+(i+1)*MS
            command = dict(id=key, input_digest=job['request'], rust_dispatch=True, status='ok',
                           legs={}, reuse=False)
            if ctrl:
                events.append(dict(event='submit', id=key, issued_ns=issued,
                                   budget_ms=(time+h.CAP-issued)//MS))
                command.update(epoch=seq, scope_digest=h.binding(job['binding']['scope']), queue_ms=i*90)
            else:
                command.update(binding=h.bound(job), checked_ns=at+82*MS)
            calls = []
            for side, slot in enumerate((0, 1+i%conf['copies'])):
                copy = dict(workers[slot])
                calls.append(dict(slot=slot, id=key, sent_ns=at))
                delay = 40 if side and mode == 'serial' else 5
                result = reply(job['body'], copy, at+delay*MS, 35 if side else 23)
                copy.update(result=result, sent_ns=at, received_ns=at+80*MS)
                command['legs'][h.FIRST[side]] = copy
            if not ctrl:
                events.append(dict(event='sent', calls=calls, memory=memory))
            received.append(dict(received_ns=at+85*MS, verified_ns=at+90*MS, row=command))
        if ctrl:
            roster = [dict(adapter=w['adapter'], generation=w['generation'], role=w['worker']['role'],
                           pid=w['worker']['pid']) for w in workers]
            events.append(dict(ack='status', workers=roster, held=False, active=None, starts=2, reserve_mib=0))
        else:
            events.append(dict(event='drained', sequence=seq))
        waves.append(dict(origin_ns=time, end_ns=time+h.CAP, drained_ns=time+850*MS,
                          deliveries=received, events=events, seq=seq))
    return dict(hello=hello, version=h.VERSION, mode=mode, profile=conf, complete=True, denial=None,
                roster=group, waves=waves, begin_ns=MS, closed_ns=8100*MS, born=str(visit), parent=4)


def example(root):
    # This fixed unit-test population is unrelated to any measured commitment.
    packets, labels, summary = p.population(root, 'fresh', '2756')
    spec = p.specification('fresh', 'a'*40, {}, packets, labels, summary, '2756', 200*MS, 10*MS)
    rows, votes = [], {}
    for visit, name in enumerate(plan()['positions'], 1):
        trace = artificial(packets, name, visit)
        d = p.directory(root, 'fresh')/name
        d.mkdir(parents=True)
        meter = dict(arm_wall_ms=8300, cpu_s=20, samples=80, sampled_tree_kib=3000000,
                     sampled_anon_kib=123, sampled_servers_kib=2300000, major_faults=2, exit=0,
                     survivors=0, immediate_survivors=0)
        stamp = dict(position=name, pressure=dict.fromkeys(r.PRESSURE,0), measurement=p.pin(trace),
                     collection_ns=8500*MS, material=p.pin([name]))
        p.write(d/'meter', meter)
        p.write(d/'measurement', trace)
        record, votes[name] = r.one(root, 'fresh', stamp, packets, labels)
        rows.append(record)
    comparisons = [dict(left=a, right=b, diff=r.changes(votes[a], votes[b])) for a,b in v.pairs()]
    return dict(version=v.VERSION, checkout='b'*40, commitment=p.pin(spec), time_fields=list(r.ORDER),
                comparisons=comparisons, original=summary, inventory=p.inventory(packets), positions=rows), spec


class Readback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as t:
            cls.report, cls.spec = example(Path(t).resolve())

    def test_round_trip(self):
        out = v.recompute(h.decode(encode(self.report)), self.spec)
        self.assertTrue(all(out['both_visits_exact_vs_first_serial'].values()))
        self.assertEqual(len(self.spec),18)
        self.assertIsNone(out['business_verification'])
        self.assertIsNone(out['financial_write_measured'])
        self.assertFalse(out['adoption_authority'])
        for q in out['modes'].values():
            self.assertEqual(q['cold_wave_ms']['n'],6)
            self.assertEqual(q['warm_wave_ms']['n'],42)
            self.assertEqual(q['charged_ms'],round(17400+q['readback_ms'],3))
            self.assertEqual(q['roles']['d1-2b']['tokens'],2400)
            self.assertEqual(q['both_correct'],self.report['original']['abstention_packets']*2)

    def test_withhold(self):
        for change in (
            lambda x: x['inventory'].reverse(),
            lambda x: x['positions'][1]['times'][0].__setitem__(8,49),
            lambda x: x['positions'][1]['workers'].reverse(),
            lambda x: x['positions'][0].update(collection_ns=1),
            lambda x: x['positions'][0]['pressure'].update(oom=1),
            lambda x: x['positions'][0]['meter'].update(survivors=1),
            lambda x: x['positions'].reverse(),
            lambda x: x['comparisons'].pop(),
            lambda x: x['original']['minor'].popitem(),
        ):
            changed = deepcopy(self.report)
            change(changed)
            with self.assertRaises(ValueError):
                v.recompute(changed,self.spec)

    def test_reversal(self):
        rows = deepcopy(self.report['inventory'])
        rows[1]['source'] = rows[2]['source']
        with self.assertRaises(ValueError):
            v.validate_inventory(rows,p.pin(rows))
        with TemporaryDirectory() as t:
            packets, answers, _ = p.population(Path(t), 'fresh', '2756')
        answers[0]['totals'].clear()
        with self.assertRaises(ValueError):
            r.actual(packets[0],answers[0],'fresh')
        packets[1],packets[3] = packets[3],packets[1]
        with self.assertRaises(ValueError):
            p.inventory(packets)


if __name__ == '__main__':
    unittest.main()
