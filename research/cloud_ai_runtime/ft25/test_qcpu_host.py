"""Public observation and adversarial controls. No process launch or performance credit."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import qcpu_box as box
import qcpu_live as live
import qcpu_observe as obs
import qcpu_plan as plan
import qcpu_verify as audit
from harness import NAME
from worker import decode, encode
import truth


def evidence(key):
    return dict(id=key,type='function',function=dict(name=NAME,arguments=encode(dict(page='R1'))))


def completed(row):
    r=deepcopy(row)
    r.update(completed=True,pressure=dict(max=0))
    return r


class Host(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history=plan.old('ft25_development_chain')['arms']
        with TemporaryDirectory() as place,redirect_stdout(StringIO()):
            d=Path(place)/'sample'
            truth.freeze(d,20261229)
            cls.packet=decode((d/'input').read_bytes())[2]
        cls.source=decode(cls.packet)['state']

    def hello(self):
        return dict(boot=live.hashed('cold session'),binary=live.hashed('binary'),profile='q8')

    def review(self):
        values=decode(self.packet)['questions']['choice']['criteria']
        return live.investigation(self.packet,dict.fromkeys(live.FIRST,None),next(iter(values)),'budget')

    def test_scope_and_issuance_bound(self):
        h=self.hello()
        g=live.prepare(h,self.packet,['two replies'],10,20,30)
        pin=g['binding']['permission']
        self.assertEqual(live.permission(h,g),pin)
        for k in ('issued_ns','first_ns','origin_ns','pair','packet'):
            self.assertNotEqual(live.permission(h,{**g,k:'changed'}),pin)
        for k in h:
            self.assertNotEqual(live.permission({**h,k:'changed'},g),pin)
        for k in (*live.REVIEW,'source'):
            x=deepcopy(g)
            b=x['binding']
            if k=='source':
                b[k]=live.hashed('changed')
            else:
                b['scope'][k]+=1
            self.assertNotEqual(live.permission(h,x),pin)
        with self.assertRaises(ValueError):
            live.prepare(h,self.packet,['first'],10,20,10+180*live.NS)
        with self.assertRaises(ValueError):
            live.prepare(h,self.packet+' ',['first'],10,20,30)

    def test_bytes_and_normalization(self):
        g=self.review()
        values=[]
        for key in ('opaque_a','opaque_b'):
            call=evidence(key)
            x,d=obs.required(g,'final',call)
            values.append((live.seal(x),obs.compare_wire(encode(x),g,'final',call,d)))
            self.assertEqual(x['messages'][1]['tool_calls'][0]['id'],key)
            self.assertEqual(d['call_sha256'],live.seal(call))
        self.assertNotEqual(values[0][0],values[1][0])
        self.assertEqual(values[0][1],values[1][1])

    def test_every_delivery_component(self):
        g=self.review()
        call=evidence('opaque_a')
        x,d=obs.required(g,'final',call)
        for other in (None,{},dict(d,call_sha256='0'*64),dict(d,facts_sha256='1'*64)):
            with self.assertRaises(ValueError):
                obs.compare_wire(encode(x),g,'final',call,other)
        for change in (lambda m: m[2].update(content=g.source[:-1]),
                       lambda m: m[2].update(tool_call_id='opaque_b'),
                       lambda m: m[1].update(tool_calls=[evidence('other')]),
                       lambda m: m.append(m[-1]),
                       lambda m: m.reverse(),
                       lambda m: m.pop()):
            y=deepcopy(x)
            change(y['messages'])
            with self.assertRaises(ValueError):
                obs.compare_wire(encode(y),g,'final',call,d)

    def test_blind_and_investigation_are_separate(self):
        blind=live.blind(self.packet)
        review=self.review()
        x,d=obs.required(blind,'blind',None)
        self.assertIsNone(d)
        self.assertNotIn('tools',x)
        y,_=obs.required(review,'evidence',None)
        self.assertNotIn('json_schema',y)
        self.assertEqual(obs.compare_wire(encode(x),blind,'blind',None,None),live.seal(x))
        self.assertEqual(obs.compare_wire(encode(y),review,'evidence',None,None),live.seal(y))
        for changed in (dict(x,tools=y['tools']),dict(x,messages=y['messages']),
                        dict(x,cache_prompt=True),dict(x,max_tokens=255)):
            with self.assertRaises(ValueError):
                obs.compare_wire(encode(changed),blind,'blind',None,None)

    def test_timings_do_not_impute_cache(self):
        data=plan.old('duels')['runs']
        for arm in data:
            for event in arm['wire']:
                costs=obs.usage(event,event['budget']['window'])
                self.assertEqual(costs['cached_tokens'],0)
                if arm['engine']=='ik':
                    self.assertIsNone(costs['cache_n'])
                else:
                    self.assertEqual(costs['cache_n'],0)
        for track in plan.old('versions')['trials']:
            if track['role']=='qwen35-9b':
                for key in ('blind','front'):
                    for event in track[key]['events']:
                        self.assertEqual(obs.usage(event,event['budget']['window'])['cached_tokens'],0)

    def test_no_truncation_or_hidden_hit(self):
        event=plan.old('duels')['runs'][0]['wire'][0]
        for change in (lambda t:t['budget'].update(rendered=0),
                       lambda t:t['budget'].update(window=8192),
                       lambda t:t['timings'].update(predicted_n=257),
                       lambda t:t['timings'].update(cache_n=False),
                       lambda t:t['usage']['prompt_tokens_details'].update(cached_tokens=1),
                       lambda t:t.update(first_ms=dict(content=t['ms']+1))):
            x=deepcopy(event)
            change(x)
            with self.assertRaises(ValueError):
                obs.usage(x)

    def test_all_original_positions(self):
        control=self.history[0]
        for arm in self.history:
            self.assertTrue(audit.compatible(audit.same(control,arm)))
        diff=audit.same(*self.history[:2])
        self.assertEqual(diff['request'],[True,True,False])
        self.assertEqual(diff['response'],[False,False,False])

    def test_no_credit_for_drift(self):
        control=completed(self.history[0])
        for edit in (lambda x:x['blind'].update(answer='a'*64),
                     lambda x:x['investigation']['native'][1].update(prompt='b'*64),
                     lambda x:x['first']['role_events'][live.FIRST[1]].update(confidence=.9),
                     lambda x:x['investigation']['tools'][0].update(facts='d'*64),
                     lambda x:x.update(final_consistent=False),
                     lambda x:x.update(completed=False)):
            row=deepcopy(control)
            row['meter'].update(arm_wall_ms=1.,sampled_tree_kib=1)
            edit(row)
            result=audit.comparison([row,row],[control,control])
            self.assertFalse(result['faster'] or result['lower_peak'] or result['matched'])

    def test_both_orders_required(self):
        ref=[completed(t) for t in self.history[:2]]
        rows=deepcopy(ref)
        rows[0]['meter']['arm_wall_ms']-=3
        rows[1]['meter']['arm_wall_ms']+=1
        rows[0]['meter']['sampled_tree_kib']-=1
        result=audit.comparison(rows,ref)
        self.assertTrue(result['matched'])
        self.assertFalse(result['faster'] or result['lower_peak'])
        rows[1]['meter']['arm_wall_ms']-=2
        self.assertTrue(audit.comparison(rows,ref)['faster'])

    def test_failed_offers_stay_in_cost(self):
        a,b=[completed(t) for t in self.history[:2]]
        b['completed']=False
        # M88 recorded the meter clock only. Give the synthetic controls
        # distinct collection costs and make both denominators explicit.
        a['collection_ms']=a['meter']['arm_wall_ms']+10
        b['collection_ms']=b['meter']['arm_wall_ms']+40
        c=audit.costs([a,b])
        self.assertAlmostEqual(c['collection_ms'],c['wall_ms']+50)
        self.assertEqual(c['consistent_per_min'],round(60000/c['wall_ms'],6))
        self.assertEqual((c['offered'],c['failures'],c['source_consistent']),(2,1,1))
        self.assertAlmostEqual(c['wall_ms'],sum(v['meter']['arm_wall_ms'] for v in (a,b)))
        self.assertIsNone(c['measured_financial_write'])
        self.assertIsNone(c['seconds_per_settlement'])

    def test_interrupted_observation(self):
        problem=dict(at='blind',reason='timeout',native=[dict(turn='blind',ticket='a'*64)])
        row=obs.refused(problem,self.packet)
        self.assertEqual(row['reason'],'timeout')
        self.assertIsNone(row['decision_status'])
        self.assertFalse(row['partial'][0]['worker_return'] or row['completed'])
        self.assertEqual(live.reason(ValueError('unreviewed diagnostic')),'unclassified')
        self.assertEqual(live.reason(TimeoutError()),'timeout')

    def test_selection_before_foreground(self):
        groups={k:[completed(v) for v in self.history[:2]] for k in plan.PARAMS}
        changes={k:dict(latency_lead=True,memory_lead=True) for k in plan.BASE}
        self.assertEqual(audit.select_leads(groups,changes)['profiles'],[])
        for k in ('release','ik'):
            for r in groups[k]:
                r['meter']['arm_wall_ms']*=.75
        for r in groups['flash']:
            r['meter']['sampled_tree_kib']-=10
        self.assertEqual(audit.select_leads(groups,changes)['profiles'],['release','flash'])
        changes['release']['latency_lead']=False
        self.assertEqual(audit.select_leads(groups,changes)['profiles'],['ik','flash'])
        groups['ik'][1]['meter']['immediate_survivors']=1
        self.assertEqual(audit.select_leads(groups,changes)['profiles'],['flash'])
        groups['flash'][0]['completed']=False
        self.assertEqual(audit.select_leads(groups,changes)['profiles'],[])

    def test_host_contract(self):
        self.assertEqual(live.PLAN,box.REGISTERED)
        self.assertEqual(len(set(box.PROGRAM)),len(box.PROGRAM))
        self.assertFalse(any('verify' in s or 'observe' in s for s in box.GUEST))
        self.assertNotIn('qcpu_observe.py',box.PROGRAM)
        self.assertEqual(plan.ORDER[:8],[x+'_a' for x in plan.PARAMS])


if __name__=='__main__':
    unittest.main()
